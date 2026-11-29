import base64
import binascii
from datetime import datetime, timezone
import hashlib
import hmac
import json
from functools import lru_cache
import os
import time
from typing import Annotated, Any, Literal
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from redis import Redis
from redis.exceptions import RedisError
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from kibichi_crypto import ED25519, verify as verify_signature_envelope

from .models import devices, report_idempotency, signals

MAX_REPORT_BODY_BYTES = int(os.environ.get("MAX_REPORT_BODY_BYTES", str(1024 * 1024)))
MAX_SIGNATURE_HEADER_BYTES = int(os.environ.get("MAX_SIGNATURE_HEADER_BYTES", "16384"))
TIMESTAMP_TOLERANCE_SECONDS = 30
NONCE_TTL_SECONDS = 120
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_MAX_REQUESTS = 60

router = APIRouter()


class ReportSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(min_length=1, max_length=128)
    nonce: str = Field(
        min_length=16,
        max_length=128,
        pattern=r"^[A-Za-z0-9._~-]+$",
    )
    timestamp: StrictInt = Field(description="Unix timestamp in seconds.")
    report: dict[str, Any]


class ReportAccepted(BaseModel):
    signal_id: uuid.UUID
    status: Literal["received"]


@lru_cache(maxsize=8)
def _engine_for_url(database_url: str) -> Engine:
    return sa.create_engine(database_url, pool_pre_ping=True)


def get_engine() -> Engine:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise HTTPException(status_code=503, detail="Database is not configured.")
    return _engine_for_url(database_url)


@lru_cache(maxsize=8)
def _redis_for_url(redis_url: str) -> Redis:
    return Redis.from_url(redis_url, decode_responses=True)


def get_redis_client() -> Redis:
    redis_url = os.environ.get("REDIS_URL")
    if not redis_url:
        raise HTTPException(status_code=503, detail="Redis is not configured.")
    return _redis_for_url(redis_url)


def canonical_report_bytes(report: ReportSubmission) -> bytes:
    serialized = json.dumps(
        report.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return serialized.encode("utf-8")


def _signature_is_valid(
    connection, report: ReportSubmission, signature: str | None
) -> bool:
    if not signature:
        return False
    device = connection.execute(
        sa.select(
            devices.c.public_key,
            devices.c.public_key_alg,
            devices.c.public_key_kid,
            devices.c.previous_public_key,
            devices.c.previous_public_key_alg,
            devices.c.previous_public_key_kid,
            devices.c.active,
        ).where(devices.c.device_id == report.device_id)
    ).first()
    if device is None or not device.active:
        return False
    if len(signature.encode("ascii", errors="ignore")) > MAX_SIGNATURE_HEADER_BYTES:
        return False
    candidates = {
        device.public_key_kid: (device.public_key, device.public_key_alg),
    }
    if device.previous_public_key is not None:
        candidates[device.previous_public_key_kid] = (
            device.previous_public_key,
            device.previous_public_key_alg,
        )
    try:
        encoded = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        try:
            versioned_envelope = json.loads(encoded)
        except (UnicodeDecodeError, json.JSONDecodeError):
            versioned_envelope = None
        if isinstance(versioned_envelope, dict):
            envelopes = versioned_envelope.get("signatures")
            if isinstance(envelopes, list):
                if not envelopes:
                    return False
                matched = False
                for envelope in envelopes:
                    if not isinstance(envelope, dict):
                        return False
                    key_id = envelope.get("kid")
                    candidate = candidates.get(key_id)
                    if candidate is None:
                        return False
                    public_key, public_key_alg = candidate
                    if envelope.get("alg") != public_key_alg:
                        return False
                    if not verify_signature_envelope(
                        envelope,
                        {key_id: public_key},
                        canonical_report_bytes(report),
                    ):
                        return False
                    matched = True
                return matched
            key_id = versioned_envelope.get("kid")
            candidate = candidates.get(key_id)
            if (
                versioned_envelope.get("v") != 2
                or candidate is None
                or versioned_envelope.get("alg") != candidate[1]
            ):
                return False
            return verify_signature_envelope(
                versioned_envelope,
                {key_id: candidate[0]},
                canonical_report_bytes(report),
            )
        ed25519_keys = [
            public_key
            for public_key, algorithm in candidates.values()
            if algorithm == ED25519
        ]
        if not ed25519_keys:
            return False
        signature_bytes = base64.b64decode(signature, validate=True)
        for public_key in ed25519_keys:
            try:
                Ed25519PublicKey.from_public_bytes(public_key).verify(
                    signature_bytes,
                    canonical_report_bytes(report),
                )
                return True
            except InvalidSignature:
                continue
        return False
    except (InvalidSignature, ValueError, binascii.Error, TypeError):
        return False
    return True


def _reserve_idempotency_key(connection, key: str) -> bool:
    values = {
        "idempotency_key": key,
        "signal_id": None,
        "response": None,
        "event": None,
    }
    dialect = connection.dialect.name
    if dialect == "postgresql":
        statement = (
            postgresql.insert(report_idempotency)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=[report_idempotency.c.idempotency_key]
            )
        )
    elif dialect == "sqlite":
        statement = (
            sqlite.insert(report_idempotency)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=[report_idempotency.c.idempotency_key]
            )
        )
    else:
        exists = connection.execute(
            sa.select(report_idempotency.c.idempotency_key).where(
                report_idempotency.c.idempotency_key == key
            )
        ).first()
        if exists:
            return False
        statement = sa.insert(report_idempotency).values(**values)
    return connection.execute(statement).rowcount == 1


def _apply_rate_limit_flag(redis_client: Redis, device_id: str, now: int) -> bool:
    bucket = now // RATE_LIMIT_WINDOW_SECONDS
    key = f"reports:rate:{device_id}:{bucket}"
    count = redis_client.incr(key)
    if count == 1:
        redis_client.expire(key, RATE_LIMIT_WINDOW_SECONDS + 1)
    return count > RATE_LIMIT_MAX_REQUESTS


def _apply_ip_rate_limit_flag(
    redis_client: Redis,
    client_ip: str,
    now: int,
) -> bool:
    secret = (
        os.environ.get("BEHAVIOUR_HASH_SECRET")
        or os.environ.get("CONSOLE_TOKEN_SECRET")
        or os.environ.get("REDIS_URL")
        or "kibichi-ip-rate-limit"
    )
    pseudonym = hmac.new(
        secret.encode("utf-8"),
        client_ip.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    bucket = now // RATE_LIMIT_WINDOW_SECONDS
    key = f"reports:ip-rate:{pseudonym}:{bucket}"
    count = redis_client.incr(key)
    if count == 1:
        redis_client.expire(key, RATE_LIMIT_WINDOW_SECONDS + 1)
    return count > RATE_LIMIT_MAX_REQUESTS


def _publish(redis_client: Redis, event: dict[str, Any]) -> None:
    from .realtime import publish_realtime_event

    publish_realtime_event(redis_client, "signal.created", event)


class ReportBodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not (
            scope["type"] == "http"
            and scope["method"] == "POST"
            and scope["path"] == "/v1/reports"
        ):
            await self.app(scope, receive, send)
            return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            max_body_bytes = int(
                os.environ.get("MAX_REPORT_BODY_BYTES", str(MAX_REPORT_BODY_BYTES))
            )
            if len(body) + len(chunk) > max_body_bytes:
                response = JSONResponse(
                    status_code=413,
                    content={
                        "detail": (
                            f"Report payload exceeds the {max_body_bytes}-byte limit."
                        )
                    },
                )
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        delivered = False

        async def receive_with_body():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, receive_with_body, send)


@router.post(
    "/v1/reports",
    status_code=202,
    response_model=ReportAccepted,
    responses={
        400: {"description": "Timestamp is outside the allowed window."},
        409: {"description": "Nonce replay detected."},
        413: {"description": "Request body exceeds the payload limit."},
        503: {"description": "Database or Redis is unavailable."},
    },
)
def create_report(
    report: ReportSubmission,
    request: Request,
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=255),
    ],
    signature: Annotated[str | None, Header(alias="X-Device-Signature")] = None,
    engine: Engine = Depends(get_engine),
    redis_client: Redis = Depends(get_redis_client),
):
    now = int(time.time())
    try:
        with engine.begin() as connection:
            if not _reserve_idempotency_key(connection, idempotency_key):
                stored = connection.execute(
                    sa.select(
                        report_idempotency.c.response,
                        report_idempotency.c.event,
                    ).where(report_idempotency.c.idempotency_key == idempotency_key)
                ).one()
                response_body, event = stored.response, stored.event
            else:
                if abs(now - report.timestamp) > TIMESTAMP_TOLERANCE_SECONDS:
                    raise HTTPException(
                        status_code=400,
                        detail="Timestamp is outside the allowed window.",
                    )
                is_valid_signature = _signature_is_valid(connection, report, signature)
                nonce_key = f"reports:nonce:{report.device_id}:{report.nonce}"
                signal_id = str(uuid.uuid4())
                if not redis_client.set(
                    nonce_key,
                    signal_id,
                    nx=True,
                    ex=NONCE_TTL_SECONDS,
                ):
                    raise HTTPException(
                        status_code=409, detail="Nonce replay detected."
                    )

                flags = []
                scoring_evidence = []
                if not is_valid_signature:
                    flags.append("bad_signature")
                    scoring_evidence.append(
                        {
                            "feature": "device_signature",
                            "value": "bad_signature",
                            "polarity": "negative",
                            "strength": "strong",
                        }
                    )
                device_rate_limited = _apply_rate_limit_flag(
                    redis_client,
                    report.device_id,
                    now,
                )
                client_ip = request.client.host if request.client else "unknown"
                ip_rate_limited = _apply_ip_rate_limit_flag(
                    redis_client,
                    client_ip,
                    now,
                )
                if device_rate_limited or ip_rate_limited:
                    flags.append("rate_limited")

                payload = report.model_dump(mode="json")
                response_body = {"signal_id": signal_id, "status": "received"}
                event = {
                    "event": "signal.created",
                    "signal_id": signal_id,
                    "device_id": report.device_id,
                    "payload": payload,
                    "flags": flags,
                    "scoring_evidence": scoring_evidence,
                }
                connection.execute(
                    sa.insert(signals).values(
                        signal_id=signal_id,
                        device_id=report.device_id,
                        nonce=report.nonce,
                        observed_at=datetime.fromtimestamp(
                            report.timestamp,
                            tz=timezone.utc,
                        ),
                        payload=payload,
                        flags=flags,
                        scoring_evidence=scoring_evidence,
                    )
                )
                from audit.chain import append_audit_record

                append_audit_record(
                    connection,
                    signal_id=signal_id,
                    actor=report.device_id,
                    action="signal.created",
                    payload={
                        "report": payload,
                        "flags": flags,
                        "scoring_evidence": scoring_evidence,
                    },
                )
                connection.execute(
                    sa.update(report_idempotency)
                    .where(report_idempotency.c.idempotency_key == idempotency_key)
                    .values(signal_id=signal_id, response=response_body, event=event)
                )
    except HTTPException:
        raise
    except (SQLAlchemyError, RedisError) as error:
        raise HTTPException(
            status_code=503,
            detail="Report storage or replay protection is unavailable.",
        ) from error

    try:
        _publish(redis_client, event)
    except RedisError as error:
        raise HTTPException(
            status_code=503,
            detail="Signal was stored, but event publication is unavailable.",
        ) from error
    return response_body
