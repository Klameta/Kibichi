import base64
import json
import time
import uuid

import fakeredis
import kibichi_api.call_stream as call_stream
import numpy as np
import pytest
import soundfile as sf
import sqlalchemy as sa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient
from kibichi_api.call_stream import CallEnvelope, derive_call_key, envelope_aad
from kibichi_api.main import app
from kibichi_api.models import devices, metadata, score_events
from kibichi_api.reports import get_engine, get_redis_client
from redis.exceptions import RedisError
from sqlalchemy.engine import URL

KEY = bytes(range(32))
KID = "simulator-kid"
DEVICE_ID = "test-call-device"


@pytest.fixture
def call_client(tmp_path, monkeypatch):
    database_path = tmp_path / "call-stream.sqlite3"
    engine = sa.create_engine(
        URL.create("sqlite", database=str(database_path)),
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            sa.insert(devices).values(
                device_id=DEVICE_ID,
                public_key=Ed25519PrivateKey.generate().public_key().public_bytes_raw(),
                active=True,
            )
        )

    redis_client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setenv(
        "CALL_STREAM_KEYS_JSON",
        json.dumps(
            {
                KID: {
                    "device_id": DEVICE_ID,
                    "key": base64.b64encode(KEY).decode("ascii"),
                }
            }
        ),
    )
    monkeypatch.setenv("CALL_SCORE_INTERVAL_SECONDS", "3")
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_redis_client] = lambda: redis_client
    try:
        with TestClient(app) as client:
            yield client, engine, redis_client
    finally:
        app.dependency_overrides.clear()
        redis_client.close()
        engine.dispose()


def _wire_envelope(
    call_id,
    seq,
    plaintext,
    *,
    nonce=None,
    wire_format="json",
    timestamp=None,
):
    nonce = seq.to_bytes(12, "big") if nonce is None else nonce
    fields = {
        "v": 1,
        "alg": "A256GCM",
        "kid": KID,
        "seq": seq,
        "ts": int(time.time()) if timestamp is None else timestamp,
        "nonce": nonce,
    }
    ciphertext = AESGCM(derive_call_key(KEY, KID, call_id)).encrypt(
        nonce,
        plaintext,
        envelope_aad(CallEnvelope(**{**fields, "ct": b""})),
    )
    if wire_format == "cbor":
        import cbor2

        return cbor2.dumps({**fields, "ct": ciphertext}), True
    encoded = {
        **fields,
        "nonce": base64.urlsafe_b64encode(nonce).decode("ascii").rstrip("="),
        "ct": base64.urlsafe_b64encode(ciphertext).decode("ascii").rstrip("="),
    }
    return json.dumps(encoded), False


def _metadata_payload():
    return json.dumps(
        {
            "type": "metadata",
            "metadata": {
                "number_type": "mobile",
                "cell_id": "synthetic-cell-001",
                "sector": "synthetic-sector-a",
                "aml_position": {"latitude": 42.6977, "longitude": 23.3219},
            },
        },
        separators=(",", ":"),
    ).encode("utf-8")


def _audio_payload():
    output = __import__("io").BytesIO()
    sf.write(
        output,
        np.zeros(2 * 16000, dtype=np.float32),
        16000,
        format="WAV",
        subtype="PCM_16",
    )
    return output.getvalue()


def _send(websocket, call_id, seq, plaintext, **kwargs):
    message, binary = _wire_envelope(call_id, seq, plaintext, **kwargs)
    websocket.send_bytes(message) if binary else websocket.send_text(message)


def test_call_stream_sends_heartbeat_before_first_message(call_client, monkeypatch):
    client, _, _ = call_client
    monkeypatch.setattr(call_stream, "CALL_STREAM_HEARTBEAT_SECONDS", 0.01)

    with client.websocket_connect(f"/v1/calls/{uuid.uuid4()}/stream") as websocket:
        assert websocket.receive_json() == {"type": "heartbeat"}


def _score_count(engine):
    with engine.connect() as connection:
        return connection.scalar(sa.select(sa.func.count()).select_from(score_events))


def _audio_queue(redis_client):
    return redis_client.xrange("voice.audio")


def test_metadata_scores_within_three_seconds_and_audio_is_queued_unscored(call_client):
    client, engine, redis_client = call_client
    call_id = str(uuid.uuid4())

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        started = time.monotonic()
        _send(websocket, call_id, 0, _metadata_payload())
        accepted = websocket.receive_json()
        score = websocket.receive_json()

        assert accepted["frame_kind"] == "metadata"
        assert score["type"] == "score"
        assert score["score"] == 50
        assert score["audio_scoring_state"] == "metadata_only"
        assert time.monotonic() - started < 3

        _send(websocket, call_id, 1, _audio_payload())
        audio_ack = websocket.receive_json()
        assert audio_ack["audio_scoring_state"] == "queued_unscored"

    queued = _audio_queue(redis_client)
    assert len(queued) == 1
    assert queued[0][1]["signal_id"] == call_id
    assert _score_count(engine) == 1


def test_websocket_accepts_post_quantum_sized_ciphertext_envelopes(call_client):
    client, _, _ = call_client
    call_id = str(uuid.uuid4())

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        _send(websocket, call_id, 0, b"x" * 4096)
        response = websocket.receive_json()
        assert response["code"] == "invalid_payload"


def test_out_of_order_sequence_is_rejected_and_audio_is_not_queued(call_client):
    client, _, redis_client = call_client
    call_id = str(uuid.uuid4())

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        _send(websocket, call_id, 0, _metadata_payload())
        websocket.receive_json()
        websocket.receive_json()
        _send(websocket, call_id, 2, _audio_payload())
        assert websocket.receive_json()["code"] == "out_of_order"
        assert websocket.receive()["code"] == 4409

    assert _audio_queue(redis_client) == []


def test_replayed_sequence_is_rejected(call_client):
    client, _, _ = call_client
    call_id = str(uuid.uuid4())

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        metadata_message, _ = _wire_envelope(call_id, 0, _metadata_payload())
        websocket.send_text(metadata_message)
        websocket.receive_json()
        websocket.receive_json()
        websocket.send_text(metadata_message)
        assert websocket.receive_json()["code"] == "replayed_sequence"
        assert websocket.receive()["code"] == 4409


def test_nonce_cannot_be_reused_with_a_different_sequence(call_client):
    client, _, _ = call_client
    call_id = str(uuid.uuid4())
    nonce = (0).to_bytes(12, "big")

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        _send(websocket, call_id, 0, _metadata_payload())
        websocket.receive_json()
        websocket.receive_json()
        _send(websocket, call_id, 1, _audio_payload(), nonce=nonce)
        assert websocket.receive_json()["code"] == "nonce_sequence_mismatch"
        assert websocket.receive()["code"] == 4409


def test_late_metadata_scores_after_audio_has_already_reached_queue(call_client):
    client, engine, redis_client = call_client
    call_id = str(uuid.uuid4())

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        _send(websocket, call_id, 0, _audio_payload())
        assert websocket.receive_json()["audio_scoring_state"] == "queued_unscored"
        assert len(_audio_queue(redis_client)) == 1
        assert _score_count(engine) == 0

        _send(websocket, call_id, 1, _metadata_payload())
        websocket.receive_json()
        score = websocket.receive_json()

    assert score["audio_scoring_state"] == "queued_unscored"
    assert score["score"] == 50
    assert _score_count(engine) == 1


def test_interval_rescore_keeps_queued_signal_unscored_when_worker_times_out(
    call_client,
    monkeypatch,
):
    client, engine, redis_client = call_client
    call_id = str(uuid.uuid4())
    monkeypatch.setattr(
        redis_client,
        "xrevrange",
        lambda *args, **kwargs: (_ for _ in ()).throw(RedisError("worker timeout")),
    )

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        _send(websocket, call_id, 0, _metadata_payload())
        websocket.receive_json()
        websocket.receive_json()
        _send(websocket, call_id, 1, _audio_payload())
        assert websocket.receive_json()["audio_scoring_state"] == "queued_unscored"

        started = time.monotonic()
        interval_score = websocket.receive_json()
        elapsed = time.monotonic() - started

        assert interval_score["trigger"] == "interval"
        assert interval_score["audio_scoring_state"] == "queued_unscored"
        assert 2.5 <= elapsed <= 5.5

    assert len(_audio_queue(redis_client)) == 1
    assert _score_count(engine) == 2


def test_interval_score_uses_available_voice_worker_result(call_client):
    client, engine, redis_client = call_client
    call_id = str(uuid.uuid4())

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        _send(websocket, call_id, 0, _metadata_payload())
        websocket.receive_json()
        initial_score = websocket.receive_json()
        _send(websocket, call_id, 1, _audio_payload())
        websocket.receive_json()
        redis_client.xadd(
            "voice.antispoof.results",
            {
                "result": json.dumps(
                    {
                        "signal_id": call_id,
                        "available": True,
                        "phi": 1.0,
                        "reason": "synthetic voice likelihood: low",
                    }
                )
            },
        )

        updated_score = websocket.receive_json()

    assert updated_score["trigger"] == "interval"
    assert updated_score["audio_scoring_state"] == "scored"
    assert updated_score["score"] > initial_score["score"]
    assert _score_count(engine) == 2


def test_cbor_envelope_is_supported(call_client):
    client, _, redis_client = call_client
    call_id = str(uuid.uuid4())

    with client.websocket_connect(f"/v1/calls/{call_id}/stream") as websocket:
        _send(websocket, call_id, 0, _metadata_payload(), wire_format="cbor")
        assert websocket.receive_json()["frame_kind"] == "metadata"
        assert websocket.receive_json()["type"] == "score"

    assert len(redis_client.xrange("voice.audio")) == 0
