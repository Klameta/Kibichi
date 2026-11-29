from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import math
import os
import time
import uuid
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Literal
import wave

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, Depends, WebSocket
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError
from redis import Redis
from redis.exceptions import RedisError
import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketDisconnect

from kibichi_observability import observe_first_score, record_score

from .models import calls, devices, score_events
from .reports import get_engine, get_redis_client
from .realtime import publish_realtime_event
from .scoring.combiner import GroupResult, Reason, combine

router = APIRouter()
logger = logging.getLogger(__name__)

MAX_ENVELOPE_BYTES = int(os.environ.get("MAX_CALL_ENVELOPE_BYTES", str(4 * 1024 * 1024)))
MAX_AUDIO_CHUNK_BYTES = int(os.environ.get("MAX_AUDIO_CHUNK_BYTES", str(2 * 1024 * 1024)))
TIMESTAMP_TOLERANCE_SECONDS = 30
DEFAULT_NONCE_TTL_SECONDS = 180
DEFAULT_SCORE_INTERVAL_SECONDS = 4
CALL_STREAM_HEARTBEAT_SECONDS = 20
FIRST_SEQUENCE_NUMBER = 0


class CallEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    v: StrictInt = Field(ge=1, le=1)
    alg: Literal["A256GCM"]
    kid: str = Field(min_length=1, max_length=128)
    seq: StrictInt = Field(ge=0, le=(1 << 96) - 1)
    ts: StrictInt
    nonce: str | bytes
    ct: str | bytes


class AMLPosition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class TelephonyMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number_type: str = Field(min_length=1, max_length=32)
    cell_id: str = Field(min_length=1, max_length=128)
    sector: str = Field(min_length=1, max_length=64)
    aml_position: AMLPosition | None = None


class StreamProtocolError(Exception):
    def __init__(self, code: str, message: str, close_code: int = 4400):
        super().__init__(message)
        self.code = code
        self.close_code = close_code


class StreamUnavailable(Exception):
    pass


def _keyring_from_environment() -> dict[str, dict[str, Any]]:
    raw = os.environ.get("CALL_STREAM_KEYS_JSON") or "{}"
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as error:
        raise StreamUnavailable("CALL_STREAM_KEYS_JSON is not valid JSON.") from error
    if not isinstance(values, dict):
        raise StreamUnavailable("CALL_STREAM_KEYS_JSON must be a JSON object.")

    keyring = {}
    for kid, entry in values.items():
        if (
            not isinstance(kid, str)
            or not kid
            or not isinstance(entry, dict)
            or not isinstance(entry.get("device_id"), str)
            or not isinstance(entry.get("key"), str)
        ):
            raise StreamUnavailable(
                "Each call stream key must define a device_id and base64 key."
            )
        try:
            key = base64.b64decode(entry["key"], validate=True)
        except (binascii.Error, ValueError) as error:
            raise StreamUnavailable(f"Invalid base64 key configured for kid {kid!r}.") from error
        if len(key) != 32:
            raise StreamUnavailable(f"Call stream key {kid!r} must contain 32 bytes.")
        keyring[kid] = {"device_id": entry["device_id"], "key": key}
    return keyring


def _decode_binary(value: str | bytes, field_name: str) -> bytes:
    if isinstance(value, bytes):
        return value
    try:
        encoded = value.encode("ascii")
        encoded += b"=" * (-len(encoded) % 4)
        return base64.b64decode(encoded, altchars=b"-_", validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as error:
        raise StreamProtocolError(
            "invalid_encoding",
            f"{field_name} must be base64url encoded.",
        ) from error


def envelope_aad(envelope: CallEnvelope) -> bytes:
    authenticated_fields = {
        "v": envelope.v,
        "alg": envelope.alg,
        "kid": envelope.kid,
        "seq": envelope.seq,
        "ts": envelope.ts,
    }
    return json.dumps(
        authenticated_fields,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _parse_wire_message(text: str | None, data: bytes | None) -> CallEnvelope:
    if text is not None:
        if len(text.encode("utf-8")) > MAX_ENVELOPE_BYTES:
            raise StreamProtocolError(
                "too_large",
                f"Envelope exceeds the {MAX_ENVELOPE_BYTES}-byte limit.",
            )
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as error:
            raise StreamProtocolError("invalid_json", "Envelope is not valid JSON.") from error
    elif data is not None:
        if len(data) > MAX_ENVELOPE_BYTES:
            raise StreamProtocolError(
                "too_large",
                f"Envelope exceeds the {MAX_ENVELOPE_BYTES}-byte limit.",
            )
        try:
            import cbor2

            raw = cbor2.loads(data)
        except Exception as error:
            raise StreamProtocolError("invalid_cbor", "Envelope is not valid CBOR.") from error
    else:
        raise StreamProtocolError("empty_envelope", "Envelope is empty.")

    try:
        return CallEnvelope.model_validate(raw)
    except ValidationError as error:
        raise StreamProtocolError("invalid_envelope", "Envelope fields are invalid.") from error


def derive_call_key(master_key: bytes, kid: str, call_id: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"kibichi-call-stream-v1",
        info=f"{kid}:{call_id}".encode("utf-8"),
    ).derive(master_key)


def _decrypt_envelope(
    envelope: CallEnvelope,
    keyring: dict[str, dict[str, Any]],
    call_id: str,
) -> tuple[bytes, str]:
    entry = keyring.get(envelope.kid)
    if entry is None:
        raise StreamProtocolError("unknown_kid", "Unknown call-stream key id.", 4401)
    if abs(int(time.time()) - envelope.ts) > TIMESTAMP_TOLERANCE_SECONDS:
        raise StreamProtocolError("stale_timestamp", "Envelope timestamp is outside ±30 seconds.")
    nonce = _decode_binary(envelope.nonce, "nonce")
    ciphertext = _decode_binary(envelope.ct, "ct")
    if len(nonce) != 12:
        raise StreamProtocolError("invalid_nonce", "A256GCM requires a 12-byte nonce.")
    if nonce != envelope.seq.to_bytes(12, "big"):
        raise StreamProtocolError(
            "nonce_sequence_mismatch",
            "Nonce must be the 12-byte big-endian sequence number.",
            4409,
        )
    if envelope.v != 1:
        raise StreamProtocolError("unsupported_version", "Only envelope version 1 is supported.")
    if len(ciphertext) > MAX_AUDIO_CHUNK_BYTES + 16:
        raise StreamProtocolError("too_large", "Decrypted chunk exceeds the audio size limit.")
    try:
        call_key = derive_call_key(entry["key"], envelope.kid, call_id)
        plaintext = AESGCM(call_key).decrypt(
            nonce,
            ciphertext,
            envelope_aad(envelope),
        )
    except Exception as error:
        raise StreamProtocolError(
            "authentication_failed",
            "Envelope authentication failed.",
            4401,
        ) from error
    return plaintext, entry["device_id"]


def _payload_kind(plaintext: bytes) -> tuple[str, dict[str, Any] | bytes]:
    if len(plaintext) <= MAX_AUDIO_CHUNK_BYTES and plaintext.startswith(b"RIFF"):
        if len(plaintext) < 12 or plaintext[8:12] != b"WAVE":
            raise StreamProtocolError("invalid_audio", "Audio chunk must be a WAV file.")
        try:
            with wave.open(BytesIO(plaintext), "rb") as audio_file:
                duration = audio_file.getnframes() / audio_file.getframerate()
        except (wave.Error, ZeroDivisionError) as error:
            raise StreamProtocolError("invalid_audio", "Audio chunk WAV is malformed.") from error
        if not 1.5 <= duration <= 2.5:
            raise StreamProtocolError(
                "invalid_audio_duration",
                "Each WAV audio chunk must be between 1.5 and 2.5 seconds.",
            )
        return "audio", plaintext
    try:
        raw = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise StreamProtocolError(
            "invalid_payload",
            "Decrypted content must be a WAV audio chunk or metadata JSON.",
        ) from error
    if not isinstance(raw, dict) or raw.get("type") != "metadata":
        raise StreamProtocolError("invalid_metadata", "Metadata frame must use type=metadata.")
    try:
        metadata = TelephonyMetadata.model_validate(raw.get("metadata"))
    except ValidationError as error:
        raise StreamProtocolError(
            "invalid_metadata",
            "Telephony metadata fields are invalid.",
        ) from error
    return "metadata", metadata.model_dump(mode="json")


def _reserve_frame(
    engine: Engine,
    redis_client: Redis,
    call_id: str,
    device_id: str,
    envelope: CallEnvelope,
    frame_kind: str,
    frame_value: dict[str, Any] | bytes,
) -> dict[str, Any]:
    nonce = _decode_binary(envelope.nonce, "nonce")
    nonce_fingerprint = hashlib.sha256(
        call_id.encode("utf-8") + b":" + envelope.kid.encode("utf-8") + b":" + nonce
    ).hexdigest()
    nonce_key = f"calls:nonce:{nonce_fingerprint}"
    try:
        with engine.begin() as connection:
            device = connection.execute(
                sa.select(devices.c.active).where(devices.c.device_id == device_id)
            ).first()
            if device is None or not device.active:
                raise StreamProtocolError(
                    "inactive_device",
                    "Device is not registered or active.",
                    4401,
                )

            call = connection.execute(
                sa.select(calls)
                .where(calls.c.call_id == call_id)
                .with_for_update()
            ).mappings().one_or_none()
            if call is None:
                connection.execute(
                    sa.insert(calls).values(
                        call_id=call_id,
                        device_id=device_id,
                        call_metadata=None,
                        last_seq=FIRST_SEQUENCE_NUMBER - 1,
                        audio_chunk_count=0,
                        status="open",
                    )
                )
                call_metadata = None
                last_seq = FIRST_SEQUENCE_NUMBER - 1
                audio_chunk_count = 0
            else:
                if call["device_id"] != device_id:
                    raise StreamProtocolError(
                        "device_mismatch",
                        "Call stream key does not own this call.",
                        4401,
                    )
                call_metadata = call["call_metadata"]
                last_seq = call["last_seq"]
                audio_chunk_count = call["audio_chunk_count"]

            expected_seq = last_seq + 1
            if envelope.seq < expected_seq:
                raise StreamProtocolError(
                    "replayed_sequence",
                    f"Sequence {envelope.seq} was already processed.",
                    4409,
                )
            if envelope.seq > expected_seq:
                raise StreamProtocolError(
                    "out_of_order",
                    f"Expected sequence {expected_seq}, received {envelope.seq}.",
                    4409,
                )
            try:
                nonce_ttl = int(
                    os.environ.get(
                        "CALL_STREAM_NONCE_TTL_SECONDS",
                        DEFAULT_NONCE_TTL_SECONDS,
                    )
                )
            except ValueError as error:
                raise StreamUnavailable(
                    "CALL_STREAM_NONCE_TTL_SECONDS must be an integer."
                ) from error
            if nonce_ttl <= 0:
                raise StreamUnavailable("CALL_STREAM_NONCE_TTL_SECONDS must be positive.")
            if not redis_client.set(
                nonce_key,
                call_id,
                nx=True,
                ex=nonce_ttl,
            ):
                raise StreamProtocolError("replayed_nonce", "Nonce has already been used.", 4409)

            values: dict[str, Any] = {
                "last_seq": envelope.seq,
                "updated_at": datetime.now(timezone.utc),
            }
            if frame_kind == "metadata":
                call_metadata = frame_value
                values["call_metadata"] = call_metadata
            else:
                audio_chunk_count += 1
                values["audio_chunk_count"] = audio_chunk_count
            connection.execute(
                sa.update(calls)
                .where(calls.c.call_id == call_id)
                .values(**values)
            )
    except StreamProtocolError:
        raise
    except (RedisError, SQLAlchemyError) as error:
        raise StreamUnavailable(
            "Call stream state or replay protection is unavailable."
        ) from error

    return {
        "metadata": call_metadata,
        "audio_chunk_count": audio_chunk_count,
        "frame_kind": frame_kind,
        "frame_value": frame_value,
    }


def _record_score_event(
    engine: Engine,
    redis_client: Redis,
    call_id: str,
    *,
    trigger: str,
) -> dict[str, Any] | None:
    with engine.connect() as connection:
        call = connection.execute(
            sa.select(
                calls.c.call_metadata,
                calls.c.audio_chunk_count,
            ).where(calls.c.call_id == call_id)
        ).mappings().one_or_none()
    if call is None or call["call_metadata"] is None:
        return None

    queued_chunks = int(call["audio_chunk_count"])
    voice_group = GroupResult(
        phi=0,
        confidence=0,
        available=False,
        reasons=[],
    )
    voice_result_available = False
    model_version = None
    if trigger == "interval":
        try:
            for _, fields in redis_client.xrevrange(
                "voice.antispoof.results",
                count=100,
            ):
                decoded_fields = {
                    key.decode("utf-8") if isinstance(key, bytes) else str(key):
                    value.decode("utf-8") if isinstance(value, bytes) else str(value)
                    for key, value in fields.items()
                }
                raw_result = decoded_fields.get("result")
                if not raw_result:
                    continue
                result = json.loads(raw_result)
                if (
                    not isinstance(result, dict)
                    or result.get("signal_id") != call_id
                ):
                    continue
                if result.get("available") is not True:
                    break
                phi = result.get("phi")
                if (
                    not isinstance(phi, (int, float))
                    or isinstance(phi, bool)
                    or not math.isfinite(phi)
                    or not -1 <= phi <= 1
                ):
                    continue
                voice_group = GroupResult(
                    phi=float(phi),
                    confidence=1,
                    available=True,
                    reasons=[
                        Reason(
                            code="call.voice_antispoof",
                            message=str(
                                result.get(
                                    "reason",
                                    "Voice-worker evidence received.",
                                )
                            ),
                            group="voice_consistency",
                        )
                    ],
                )
                reported_model_version = result.get("model_version")
                if isinstance(reported_model_version, str) and len(reported_model_version) <= 80:
                    model_version = reported_model_version
                voice_result_available = True
                break
        except (RedisError, json.JSONDecodeError, TypeError, ValueError):
            logger.exception(
                "Voice-worker result lookup failed for call %s; scoring remains unscored.",
                call_id,
            )

    score = combine(
        {
            "location_consistency": GroupResult(
                phi=0,
                confidence=0,
                available=True,
                reasons=[
                    Reason(
                        code="call.telephony_metadata_received",
                        message=(
                            "Telephony metadata is available; no calibrated metadata "
                            "prior is configured, so its contribution is neutral."
                        ),
                        group="location_consistency",
                    )
                ],
            ),
            "voice_consistency": GroupResult(
                phi=voice_group.phi,
                confidence=voice_group.confidence,
                available=voice_group.available,
                reasons=voice_group.reasons,
            ),
        }
    )
    snapshot = {
        "metadata": call["call_metadata"],
        "audio_chunks_queued": queued_chunks,
        "audio_scoring_state": (
            "scored"
            if voice_result_available
            else "queued_unscored"
            if queued_chunks
            else "metadata_only"
        ),
        "trigger": trigger,
    }
    feature_values = {
        "location_consistency": {
            "phi": 0.0,
            "confidence": 0.0,
            "available": True,
            "metadata": call["call_metadata"],
        },
        "voice_consistency": {
            "phi": voice_group.phi,
            "confidence": voice_group.confidence,
            "available": voice_group.available,
        },
        "audio_chunks_queued": queued_chunks,
    }
    event_id = str(uuid.uuid4())
    with engine.begin() as connection:
        connection.execute(
            sa.insert(score_events).values(
                score_event_id=event_id,
                call_id=call_id,
                score=score.value,
                label=score.label,
                trigger=trigger,
                reasons=[reason.__dict__ for reason in score.reasons],
                missing_groups=score.missing_groups,
                config_version=score.config_version,
                model_version=model_version,
                feature_values=feature_values,
                input_snapshot=snapshot,
            )
        )
        from audit.chain import append_audit_record

        append_audit_record(
            connection,
            signal_id=call_id,
            actor="system:scoring",
            action="score.updated",
            payload={
                "score_event_id": event_id,
                "score": score.value,
                "label": score.label,
                "feature_values": feature_values,
                "reasons": [reason.__dict__ for reason in score.reasons],
            },
        )
    record_score(score.value, score.label, trigger)
    result = {
        "type": "score",
        "score_event_id": event_id,
        "score": score.value,
        "label": score.label,
        "config_version": score.config_version,
        "missing_groups": score.missing_groups,
        "audio_scoring_state": snapshot["audio_scoring_state"],
        "trigger": trigger,
        "feature_values": feature_values,
        "reasons": [reason.__dict__ for reason in score.reasons],
    }
    publish_realtime_event(
        redis_client,
        "score.updated",
        {"event": "score.updated", "call_id": call_id, **result},
    )
    return result


def _score_interval_seconds() -> float:
    try:
        interval = float(
            os.environ.get(
                "CALL_SCORE_INTERVAL_SECONDS",
                str(DEFAULT_SCORE_INTERVAL_SECONDS),
            )
        )
    except ValueError as error:
        raise StreamUnavailable("CALL_SCORE_INTERVAL_SECONDS must be numeric.") from error
    if not 3 <= interval <= 5:
        raise StreamUnavailable("CALL_SCORE_INTERVAL_SECONDS must be between 3 and 5.")
    return interval


async def _send_protocol_error(websocket: WebSocket, error: StreamProtocolError) -> None:
    await websocket.send_json({"type": "error", "code": error.code, "detail": str(error)})
    await websocket.close(code=error.close_code, reason=error.code)


@router.websocket("/v1/calls/{call_id}/stream")
async def stream_call(
    websocket: WebSocket,
    call_id: str,
    engine: Engine = Depends(get_engine),
    redis_client: Redis = Depends(get_redis_client),
):
    await websocket.accept()
    try:
        normalized_call_id = str(uuid.UUID(call_id))
        keyring = _keyring_from_environment()
        interval = _score_interval_seconds()
        if not keyring:
            raise StreamUnavailable("No call-stream keys are configured.")
    except (ValueError, StreamUnavailable) as error:
        await websocket.send_json(
            {"type": "error", "code": "configuration", "detail": str(error)}
        )
        await websocket.close(code=1011, reason="configuration")
        return

    last_score_at: float | None = None
    connected_at = time.monotonic()
    has_observed_first_score = False
    while True:
        try:
            timeout = CALL_STREAM_HEARTBEAT_SECONDS
            if last_score_at is not None:
                timeout = max(0.01, interval - (time.monotonic() - last_score_at))
            message = await asyncio.wait_for(websocket.receive(), timeout=timeout)
        except asyncio.TimeoutError:
            if last_score_at is None:
                try:
                    await websocket.send_json({"type": "heartbeat"})
                    continue
                except WebSocketDisconnect:
                    return
            try:
                event = await run_in_threadpool(
                    _record_score_event,
                    engine,
                    redis_client,
                    normalized_call_id,
                    trigger="interval",
                )
                if event is not None:
                    if not has_observed_first_score:
                        observe_first_score(time.monotonic() - connected_at)
                        has_observed_first_score = True
                    await websocket.send_json(event)
                last_score_at = time.monotonic()
                continue
            except (SQLAlchemyError, RedisError):
                logger.exception("Could not rescore call %s.", normalized_call_id)
                await websocket.close(code=1011, reason="scoring_unavailable")
                return

        if message["type"] == "websocket.disconnect":
            return
        try:
            envelope = _parse_wire_message(message.get("text"), message.get("bytes"))
            plaintext, device_id = _decrypt_envelope(
                envelope,
                keyring,
                normalized_call_id,
            )
            frame_kind, frame_value = _payload_kind(plaintext)
            await run_in_threadpool(
                _reserve_frame,
                engine,
                redis_client,
                normalized_call_id,
                device_id,
                envelope,
                frame_kind,
                frame_value,
            )
            if frame_kind == "audio":
                audio = frame_value
                await run_in_threadpool(
                    redis_client.xadd,
                    "voice.audio",
                    {
                        "signal_id": normalized_call_id,
                        "call_id": normalized_call_id,
                        "device_id": device_id,
                        "seq": str(envelope.seq),
                        "ts": str(envelope.ts),
                        "audio_wav_b64": base64.b64encode(audio).decode("ascii"),
                    },
                )
            await websocket.send_json(
                {
                    "type": "accepted",
                    "seq": envelope.seq,
                    "frame_kind": frame_kind,
                    "audio_scoring_state": (
                        "queued_unscored" if frame_kind == "audio" else "metadata_received"
                    ),
                }
            )
            if frame_kind == "metadata" and last_score_at is None:
                score_event = await run_in_threadpool(
                    _record_score_event,
                    engine,
                    redis_client,
                    normalized_call_id,
                    trigger="metadata",
                )
                if score_event is not None:
                    if not has_observed_first_score:
                        observe_first_score(time.monotonic() - connected_at)
                        has_observed_first_score = True
                    await websocket.send_json(score_event)
                    last_score_at = time.monotonic()
            elif last_score_at is not None and time.monotonic() - last_score_at >= interval:
                score_event = await run_in_threadpool(
                    _record_score_event,
                    engine,
                    redis_client,
                    normalized_call_id,
                    trigger="interval",
                )
                if score_event is not None:
                    if not has_observed_first_score:
                        observe_first_score(time.monotonic() - connected_at)
                        has_observed_first_score = True
                    await websocket.send_json(score_event)
                last_score_at = time.monotonic()
        except StreamProtocolError as error:
            await _send_protocol_error(websocket, error)
            return
        except StreamUnavailable as error:
            await websocket.send_json(
                {"type": "error", "code": "service_unavailable", "detail": str(error)}
            )
            await websocket.close(code=1011, reason="service_unavailable")
            return
        except (SQLAlchemyError, RedisError):
            logger.exception("Call stream processing failed for %s.", normalized_call_id)
            await websocket.send_json(
                {
                    "type": "error",
                    "code": "service_unavailable",
                    "detail": "Call stream storage or queue is unavailable.",
                }
            )
            await websocket.close(code=1011, reason="service_unavailable")
            return
        except Exception:
            logger.exception("Unexpected call stream failure for %s.", normalized_call_id)
            await websocket.close(code=1011, reason="internal_error")
            return
