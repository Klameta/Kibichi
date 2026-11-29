import base64
import io
import json
import uuid
import zipfile
from datetime import datetime, timezone

import fakeredis
import pytest
import sqlalchemy as sa
from audit.__main__ import main as audit_cli
from audit.chain import AuditChainError, append_audit_record, verify_audit_chain
from audit.pack import AuditPackError, create_audit_pack, verify_audit_pack
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from kibichi_api.main import app
from kibichi_api.models import (
    accounts,
    audit_log,
    calls,
    config_versions,
    decisions,
    devices,
    metadata,
    model_versions,
    score_events,
    signals,
    transcripts,
)
from kibichi_api.realtime import issue_access_token, publish_realtime_event
from kibichi_api.reports import get_engine, get_redis_client
from sqlalchemy.engine import URL

TOKEN_SECRET = "test-audit-console-token-secret-long-enough"
SIGNING_SEED = bytes(range(32))


@pytest.fixture
def audit_client(tmp_path, monkeypatch):
    database_path = tmp_path / "audit.sqlite3"
    engine = sa.create_engine(
        URL.create("sqlite", database=str(database_path)),
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    metadata.create_all(engine)
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setenv("CONSOLE_TOKEN_SECRET", TOKEN_SECRET)
    monkeypatch.setenv(
        "AUDIT_SIGNING_KEY",
        base64.b64encode(SIGNING_SEED).decode("ascii"),
    )
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_redis_client] = lambda: redis_client
    try:
        with TestClient(app) as client:
            yield client, engine, redis_client
    finally:
        app.dependency_overrides.clear()
        redis_client.close()
        engine.dispose()


def _insert_evidence(engine):
    signal_id = str(uuid.uuid4())
    with engine.begin() as connection:
        connection.execute(
            sa.insert(accounts).values(
                account_id="audit-account", registration_level="verified"
            )
        )
        connection.execute(
            sa.insert(devices).values(
                device_id="audit-device",
                public_key=Ed25519PrivateKey.generate().public_key().public_bytes_raw(),
                active=True,
                account_id="audit-account",
            )
        )
        connection.execute(
            sa.insert(signals).values(
                signal_id=signal_id,
                device_id="audit-device",
                nonce="audit-nonce-unique",
                observed_at=datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc),
                payload={"category": "fire", "location": "synthetic"},
                flags=["verified"],
                scoring_evidence=[{"feature": "signature", "value": "valid"}],
            )
        )
        connection.execute(
            sa.insert(calls).values(
                call_id=signal_id,
                device_id="audit-device",
                call_metadata={"cell_id": "synthetic-cell"},
                last_seq=1,
                audio_chunk_count=1,
                status="open",
            )
        )
        connection.execute(
            sa.insert(score_events).values(
                score_event_id=str(uuid.uuid4()),
                call_id=signal_id,
                score=81.5,
                label="credible",
                trigger="interval",
                reasons=[
                    {
                        "code": "place.residential",
                        "message": "Residential location supports fire report.",
                        "contribution": 12.5,
                    }
                ],
                missing_groups=[],
                config_version="scoring-v3",
                model_version="voice-v2",
                feature_values={
                    "place": {"phi": 0.8, "confidence": 0.9},
                    "voice": {"phi": 0.2, "confidence": 0.5},
                },
                input_snapshot={"source": "synthetic-test"},
            )
        )
        connection.execute(
            sa.insert(decisions).values(
                decision_id=str(uuid.uuid4()),
                signal_id=signal_id,
                account_id="audit-account",
                device_id="audit-device",
                outcome="genuine",
            )
        )
        connection.execute(
            sa.insert(config_versions).values(
                config_name="scoring",
                version="scoring-v3",
                checksum="a" * 64,
                configuration={"bias": 0.1},
            )
        )
        connection.execute(
            sa.insert(model_versions).values(
                model_name="voice-antispoof",
                version="voice-v2",
                checksum="b" * 64,
                details={"runtime": "onnx"},
            )
        )
    return signal_id


def test_hash_chain_verifier_detects_tampered_row(tmp_path):
    engine = sa.create_engine(
        URL.create("sqlite", database=str(tmp_path / "audit-chain.sqlite3"))
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        append_audit_record(
            connection,
            signal_id="signal-1",
            actor="operator-1",
            action="decision.made",
            payload={"outcome": "genuine"},
        )
        append_audit_record(
            connection,
            signal_id="signal-2",
            actor="operator-2",
            action="signal.created",
            payload={"category": "fire"},
        )

    assert verify_audit_chain(engine)["entries"] == 2
    with engine.begin() as connection:
        connection.execute(
            sa.update(audit_log)
            .where(audit_log.c.sequence == 1)
            .values(payload={"outcome": "tampered"})
        )

    with pytest.raises(AuditChainError, match="payload hash mismatch"):
        verify_audit_chain(engine)
    engine.dispose()


def test_audit_chain_supports_dual_signing_and_verification(tmp_path, monkeypatch):
    engine = sa.create_engine(
        URL.create("sqlite", database=str(tmp_path / "audit-signatures.sqlite3"))
    )
    metadata.create_all(engine)
    keys = [bytes(range(32)), bytes(range(32, 64))]
    signing_specs = {}
    verify_specs = {}
    for index, private_bytes in enumerate(keys):
        private_key = Ed25519PrivateKey.from_private_bytes(private_bytes)
        public_key = private_key.public_key().public_bytes_raw()
        kid = f"audit-v{index + 1}"
        signing_specs[kid] = {
            "alg": "ED25519",
            "private_key": base64.b64encode(private_bytes).decode("ascii"),
            "public_key": base64.b64encode(public_key).decode("ascii"),
        }
        verify_specs[kid] = base64.b64encode(public_key).decode("ascii")
    monkeypatch.setenv("AUDIT_SIGNING_KEYS_JSON", json.dumps(signing_specs))
    monkeypatch.setenv("AUDIT_VERIFY_KEYS_JSON", json.dumps(verify_specs))

    with engine.begin() as connection:
        record = append_audit_record(
            connection,
            signal_id="signal-dual-signed",
            actor="operator-1",
            action="decision.made",
            payload={"outcome": "genuine"},
        )

    result = verify_audit_chain(engine)
    assert len(record["signatures"]) == 2
    assert result["signatures_verified"] == 2
    assert result["signatures_unverified"] == 0
    engine.dispose()


def test_audit_pack_supports_dual_signatures(audit_client, monkeypatch):
    _, engine, redis_client = audit_client
    signal_id = _insert_evidence(engine)
    keys = [bytes(range(32)), bytes(range(32, 64))]
    signing_specs = {}
    for index, private_bytes in enumerate(keys):
        private_key = Ed25519PrivateKey.from_private_bytes(private_bytes)
        signing_specs[f"pack-v{index + 1}"] = {
            "alg": "ED25519",
            "private_key": base64.b64encode(private_bytes).decode("ascii"),
            "public_key": base64.b64encode(
                private_key.public_key().public_bytes_raw()
            ).decode("ascii"),
        }
    monkeypatch.setenv("AUDIT_SIGNING_KEYS_JSON", json.dumps(signing_specs))

    pack = create_audit_pack(engine, redis_client, signal_id)
    manifest = verify_audit_pack(pack)

    assert manifest["format"] == "kibichi-audit-pack-v2"
    assert {signature["kid"] for signature in manifest["signatures"]} == {
        "pack-v1",
        "pack-v2",
    }


def test_signed_pack_contains_operator_snapshot_and_all_evidence(
    audit_client, tmp_path
):
    client, engine, redis_client = audit_client
    signal_id = _insert_evidence(engine)
    transcript_event = publish_realtime_event(
        redis_client,
        f"transcript:{signal_id}",
        {
            "event": "transcript.partial",
            "signal_id": signal_id,
            "text": "fire",
            "transcript": "There is a fire at synthetic location.",
            "language": "en",
            "processed_at": "2026-11-28T12:00:02+00:00",
            "available": True,
            "life_threat_override": False,
        },
    )
    with engine.begin() as connection:
        connection.execute(
            sa.insert(transcripts).values(
                transcript_event_id=str(uuid.uuid4()),
                signal_id=signal_id,
                text="fire",
                transcript="There is a fire at synthetic location.",
                language="en",
                available=True,
                life_threat_override=False,
                payload=transcript_event,
                created_at=datetime(2026, 11, 28, 12, 0, 2, tzinfo=timezone.utc),
            )
        )
    token = issue_access_token("operator-1", "operator", secret=TOKEN_SECRET)
    headers = {"Authorization": f"Bearer {token}"}

    operator_view = client.get("/v1/signals", headers=headers).json()["items"][0]
    response = client.get(f"/v1/audit/{signal_id}/pack", headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    manifest = verify_audit_pack(response.content)
    assert manifest["signal_id"] == signal_id

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert set(archive.namelist()) == {
            "signal.json",
            "score_events.json",
            "decision.json",
            "model_versions.json",
            "config_versions.json",
            "transcript.json",
            "manifest.json",
            "manifest.sig",
            "manifest.pub",
        }
        signal_data = json.loads(archive.read("signal.json"))
        score_data = json.loads(archive.read("score_events.json"))
        decision_data = json.loads(archive.read("decision.json"))
        model_data = json.loads(archive.read("model_versions.json"))
        config_data = json.loads(archive.read("config_versions.json"))
        transcript_data = json.loads(archive.read("transcript.json"))

    assert signal_data == operator_view
    assert score_data[0]["feature_values"] == {
        "place": {"phi": 0.8, "confidence": 0.9},
        "voice": {"phi": 0.2, "confidence": 0.5},
    }
    assert score_data[0]["reasons"][0]["code"] == "place.residential"
    assert decision_data["outcome"] == "genuine"
    assert model_data[0]["version"] == "voice-v2"
    assert config_data[0]["version"] == "scoring-v3"
    assert transcript_data["text"] == "There is a fire at synthetic location."
    assert len(transcript_data["partials"]) == 1
    assert transcript_data["partials"][0] == transcript_event

    pack_path = tmp_path / "evidence.zip"
    pack_path.write_bytes(response.content)
    assert audit_cli(["verify", str(pack_path)]) == 0


def test_offline_verifier_rejects_modified_pack_contents(audit_client):
    client, engine, _ = audit_client
    signal_id = _insert_evidence(engine)
    token = issue_access_token("operator-1", "operator", secret=TOKEN_SECRET)
    response = client.get(
        f"/v1/audit/{signal_id}/pack",
        headers={"Authorization": f"Bearer {token}"},
    )
    with zipfile.ZipFile(io.BytesIO(response.content)) as source:
        files = {name: source.read(name) for name in source.namelist()}
    files["signal.json"] = files["signal.json"].replace(
        b'"category":"fire"', b'"category":"hoax"'
    )
    modified = io.BytesIO()
    with zipfile.ZipFile(modified, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)

    with pytest.raises(AuditPackError, match="File hash mismatch"):
        verify_audit_pack(modified.getvalue())


def test_pack_requires_a_known_signal(audit_client):
    client, _, _ = audit_client
    token = issue_access_token("operator-1", "operator", secret=TOKEN_SECRET)

    response = client.get(
        f"/v1/audit/{uuid.uuid4()}/pack",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 404
