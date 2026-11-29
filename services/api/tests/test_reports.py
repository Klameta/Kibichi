import base64
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import fakeredis
import pytest
import sqlalchemy as sa
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from kibichi_api.main import app
from kibichi_api.models import devices, metadata, report_idempotency, signals
from kibichi_api.reports import (
    MAX_REPORT_BODY_BYTES,
    ReportSubmission,
    canonical_report_bytes,
    get_engine,
    get_redis_client,
)
from kibichi_crypto import sign
from sqlalchemy.engine import URL


def _request_body():
    return {
        "device_id": "test-device",
        "nonce": f"nonce-{uuid.uuid4().hex}",
        "timestamp": int(time.time()),
        "report": {"category": "fictional-test", "detail": "no real incident"},
    }


def _headers(private_key, body, idempotency_key=None, signature=True):
    headers = {"Idempotency-Key": idempotency_key or str(uuid.uuid4())}
    if signature:
        message = canonical_report_bytes(ReportSubmission.model_validate(body))
        signed = private_key.sign(message)
        headers["X-Device-Signature"] = base64.b64encode(signed).decode("ascii")
    return headers


def _signal_count(engine):
    with engine.connect() as connection:
        return connection.scalar(sa.select(sa.func.count()).select_from(signals))


def _signal_by_id(engine, signal_id):
    with engine.connect() as connection:
        return (
            connection.execute(
                sa.select(signals).where(signals.c.signal_id == signal_id)
            )
            .mappings()
            .one()
        )


def _event_for(subscriber, signal_id):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        message = subscriber.get_message(timeout=0.1)
        if message and message["type"] == "message":
            event = json.loads(message["data"])
            if event["signal_id"] == signal_id:
                return event
    return None


def _subscribe_to_events(redis_client):
    subscriber = redis_client.pubsub()
    subscriber.subscribe("signal.created")
    subscriber.get_message(timeout=1)
    return subscriber


@pytest.fixture
def test_client(tmp_path):
    database_path = tmp_path / "reports.sqlite3"
    engine = sa.create_engine(
        URL.create("sqlite", database=str(database_path)),
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
    metadata.create_all(engine)

    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    with engine.begin() as connection:
        connection.execute(
            sa.insert(devices).values(
                device_id="test-device",
                public_key=public_key,
                active=True,
            )
        )

    redis_client = fakeredis.FakeRedis(decode_responses=True)
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_redis_client] = lambda: redis_client
    try:
        with TestClient(app) as client:
            yield client, engine, redis_client, private_key
    finally:
        app.dependency_overrides.clear()
        redis_client.close()
        engine.dispose()


def test_happy_path_persists_signal_and_publishes_event(test_client):
    client, engine, redis_client, private_key = test_client
    body = _request_body()
    subscriber = _subscribe_to_events(redis_client)

    response = client.post(
        "/v1/reports",
        json=body,
        headers=_headers(private_key, body),
    )

    assert response.status_code == 202
    assert response.json()["status"] == "received"
    signal = _signal_by_id(engine, response.json()["signal_id"])
    assert signal["payload"] == body
    assert signal["flags"] == []
    assert (
        _event_for(subscriber, response.json()["signal_id"])["event"]
        == "signal.created"
    )
    subscriber.close()


def test_invalid_and_missing_signatures_are_accepted_as_strong_negative_evidence(
    test_client,
):
    client, engine, redis_client, private_key = test_client
    bad_signature_body = _request_body()
    bad_signature = _headers(private_key, bad_signature_body)
    bad_signature["X-Device-Signature"] = "not-valid-base64"
    missing_signature_body = _request_body()
    missing_signature_body["device_id"] = "unknown-device"
    subscriber = _subscribe_to_events(redis_client)

    responses = [
        client.post("/v1/reports", json=bad_signature_body, headers=bad_signature),
        client.post(
            "/v1/reports",
            json=missing_signature_body,
            headers=_headers(private_key, missing_signature_body, signature=False),
        ),
    ]

    assert [response.status_code for response in responses] == [202, 202]
    for response in responses:
        signal = _signal_by_id(engine, response.json()["signal_id"])
        assert signal["flags"] == ["bad_signature"]
        assert signal["scoring_evidence"] == [
            {
                "feature": "device_signature",
                "value": "bad_signature",
                "polarity": "negative",
                "strength": "strong",
            }
        ]
        event = _event_for(subscriber, response.json()["signal_id"])
        assert event["scoring_evidence"] == signal["scoring_evidence"]
    subscriber.close()


def test_replayed_nonce_is_rejected(test_client):
    client, engine, _, private_key = test_client
    body = _request_body()

    accepted = client.post(
        "/v1/reports",
        json=body,
        headers=_headers(private_key, body),
    )
    replay = client.post(
        "/v1/reports",
        json=body,
        headers=_headers(private_key, body),
    )

    assert accepted.status_code == 202
    assert replay.status_code == 409
    assert _signal_count(engine) == 1


def test_stale_timestamp_is_rejected(test_client):
    client, engine, _, private_key = test_client
    body = _request_body()
    body["timestamp"] -= 31

    response = client.post(
        "/v1/reports",
        json=body,
        headers=_headers(private_key, body),
    )

    assert response.status_code == 400
    assert _signal_count(engine) == 0


def test_idempotency_key_returns_stored_response(test_client):
    from kibichi_api import reports

    client, engine, _, private_key = test_client
    body = _request_body()
    headers = _headers(private_key, body, idempotency_key="same-report")

    first = client.post("/v1/reports", json=body, headers=headers)
    original_time = int(time.time())
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(reports.time, "time", lambda: original_time + 31)
        second = client.post("/v1/reports", json=body, headers=headers)

    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert _signal_count(engine) == 1
    with engine.connect() as connection:
        assert (
            connection.scalar(
                sa.select(sa.func.count()).select_from(report_idempotency)
            )
            == 1
        )


def test_oversized_request_body_is_rejected(test_client):
    client, _, _, private_key = test_client
    body = {
        **_request_body(),
        "report": {"detail": "x" * MAX_REPORT_BODY_BYTES},
    }
    response = client.post(
        "/v1/reports",
        content=json.dumps(body),
        headers={
            **_headers(private_key, _request_body()),
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 413


def test_post_quantum_key_and_signature_sizes_fit_http_limits(test_client):
    client, engine, _, _ = test_client
    pq_public_key = bytes([7]) * 1952
    pq_signature = bytes([8]) * 3381
    with engine.begin() as connection:
        connection.execute(
            sa.insert(devices).values(
                device_id="pq-sized-device",
                public_key=pq_public_key,
                public_key_alg="ED25519-ML-DSA-65",
                public_key_kid="pq-sized-kid",
                active=True,
            )
        )
    body = {**_request_body(), "device_id": "pq-sized-device"}
    signature_envelope = {
        "v": 2,
        "alg": "ED25519-ML-DSA-65",
        "kid": "pq-sized-kid",
        "nonce": "",
        "ct": base64.urlsafe_b64encode(pq_signature).decode("ascii").rstrip("="),
    }
    encoded_signature = (
        base64.urlsafe_b64encode(
            json.dumps(signature_envelope, separators=(",", ":")).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )

    response = client.post(
        "/v1/reports",
        json=body,
        headers={
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Device-Signature": encoded_signature,
        },
    )

    assert response.status_code == 202
    assert _signal_by_id(engine, response.json()["signal_id"])["flags"] == [
        "bad_signature"
    ]
    with engine.connect() as connection:
        assert (
            connection.scalar(
                sa.select(devices.c.public_key).where(
                    devices.c.device_id == "pq-sized-device"
                )
            )
            == pq_public_key
        )


def test_device_report_accepts_dual_signed_key_rotation(test_client):
    client, engine, _, _ = test_client
    old_private_key = Ed25519PrivateKey.generate()
    current_private_key = Ed25519PrivateKey.generate()
    old_seed = old_private_key.private_bytes_raw()
    current_seed = current_private_key.private_bytes_raw()
    old_public_key = old_private_key.public_key().public_bytes_raw()
    current_public_key = current_private_key.public_key().public_bytes_raw()
    with engine.begin() as connection:
        connection.execute(
            sa.insert(devices).values(
                device_id="rotating-device",
                public_key=current_public_key,
                public_key_alg="ED25519",
                public_key_kid="device-current",
                previous_public_key=old_public_key,
                previous_public_key_alg="ED25519",
                previous_public_key_kid="device-previous",
                active=True,
            )
        )
    body = {**_request_body(), "device_id": "rotating-device"}
    message = canonical_report_bytes(ReportSubmission.model_validate(body))
    signatures = [
        sign("device-previous", old_seed, message),
        sign("device-current", current_seed, message),
    ]
    encoded_signature = (
        base64.urlsafe_b64encode(
            json.dumps({"signatures": signatures}, separators=(",", ":")).encode(
                "utf-8"
            )
        )
        .decode("ascii")
        .rstrip("=")
    )

    response = client.post(
        "/v1/reports",
        json=body,
        headers={
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Device-Signature": encoded_signature,
        },
    )

    assert response.status_code == 202
    assert _signal_by_id(engine, response.json()["signal_id"])["flags"] == []


def test_rate_limit_only_adds_a_flag(test_client, monkeypatch):
    from kibichi_api import reports

    client, engine, _, private_key = test_client
    monkeypatch.setattr(reports, "RATE_LIMIT_MAX_REQUESTS", 1)
    responses = []
    for _ in range(2):
        body = _request_body()
        responses.append(
            client.post(
                "/v1/reports",
                json=body,
                headers=_headers(private_key, body),
            )
        )

    assert [response.status_code for response in responses] == [202, 202]
    assert _signal_by_id(engine, responses[1].json()["signal_id"])["flags"] == [
        "rate_limited"
    ]


def test_ip_rate_limit_accepts_signal_and_marks_it(test_client, monkeypatch):
    from kibichi_api import reports

    client, engine, _, private_key = test_client
    monkeypatch.setattr(reports, "_apply_rate_limit_flag", lambda *_: False)
    monkeypatch.setattr(reports, "_apply_ip_rate_limit_flag", lambda *_: True)
    body = _request_body()

    response = client.post(
        "/v1/reports",
        json=body,
        headers=_headers(private_key, body),
    )

    assert response.status_code == 202
    assert _signal_by_id(engine, response.json()["signal_id"])["flags"] == [
        "rate_limited"
    ]


def test_one_hundred_parallel_reports_are_accepted(test_client):
    client, engine, _, private_key = test_client

    def submit(_):
        body = _request_body()
        return client.post(
            "/v1/reports",
            json=body,
            headers=_headers(private_key, body),
        )

    with ThreadPoolExecutor(max_workers=20) as executor:
        responses = list(executor.map(submit, range(100)))

    assert all(response.status_code == 202 for response in responses)
    assert len({response.json()["signal_id"] for response in responses}) == 100
    assert _signal_count(engine) == 100


def test_openapi_describes_required_idempotency_and_neutral_acceptance():
    operation = app.openapi()["paths"]["/v1/reports"]["post"]
    parameters = {parameter["name"]: parameter for parameter in operation["parameters"]}

    assert parameters["Idempotency-Key"]["required"] is True
    assert parameters["X-Device-Signature"]["required"] is False
    assert "202" in operation["responses"]
    assert "400" in operation["responses"]
    assert "409" in operation["responses"]
