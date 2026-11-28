from datetime import datetime, timezone
import json
import uuid

import fakeredis
from fastapi.testclient import TestClient
import sqlalchemy as sa
from sqlalchemy.engine import URL

from kibichi_api.main import app
from kibichi_api.models import audit_log, decisions, metadata, signals
from kibichi_api.realtime import issue_access_token
from kibichi_api.reports import get_engine, get_redis_client

TOKEN_SECRET = "test-console-secret-longer-than-thirty-two-bytes"


def _token():
    return issue_access_token("operator-test", "operator", secret=TOKEN_SECRET)


def test_question_and_decision_actions_are_authorized_persisted_audited_and_published(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "console-actions.sqlite3"
    engine = sa.create_engine(
        URL.create("sqlite", database=str(database_path)),
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    metadata.create_all(engine)
    signal_id = str(uuid.uuid4())
    with engine.begin() as connection:
        connection.execute(
            sa.insert(signals).values(
                signal_id=signal_id,
                device_id="unregistered-device",
                nonce="test-nonce",
                observed_at=datetime.now(timezone.utc),
                payload={"category": "fire"},
                flags=[],
                scoring_evidence=[],
            )
        )

    redis_client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setenv("CONSOLE_TOKEN_SECRET", TOKEN_SECRET)
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_redis_client] = lambda: redis_client

    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {_token()}"}
            question = client.get(
                f"/v1/signals/{signal_id}/question?locale=bg",
                headers=headers,
            )
            assert question.status_code == 200
            assert question.json()["question"]
            assert set(question.json()) == {"question"}

            decision = client.post(
                f"/v1/signals/{signal_id}/decision",
                headers=headers,
                json={"outcome": "credible", "reason": "Location confirmed by caller."},
            )
            assert decision.status_code == 201
            assert decision.json()["outcome"] == "credible"

        with engine.connect() as connection:
            stored = connection.execute(
                sa.select(decisions).where(decisions.c.signal_id == signal_id)
            ).mappings().one()
            audit = connection.execute(
                sa.select(audit_log).where(audit_log.c.signal_id == signal_id)
            ).mappings().one()
        assert stored["outcome"] == "credible"
        assert audit["actor"] == "operator-test"
        assert audit["payload"]["reason"] == "Location confirmed by caller."

        stream_events = redis_client.xrange("realtime:events")
        event = json.loads(stream_events[-1][1]["event"])
        assert event["type"] == "decision.made"
        assert event["signal_id"] == signal_id
    finally:
        app.dependency_overrides.clear()
        redis_client.close()
        engine.dispose()


def test_decision_rejects_missing_signal_and_invalid_outcome(tmp_path, monkeypatch):
    engine = sa.create_engine(
        URL.create("sqlite", database=str(tmp_path / "console-actions-errors.sqlite3"))
    )
    metadata.create_all(engine)
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setenv("CONSOLE_TOKEN_SECRET", TOKEN_SECRET)
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_redis_client] = lambda: redis_client
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {_token()}"}
            missing = client.post(
                f"/v1/signals/{uuid.uuid4()}/decision",
                headers=headers,
                json={"outcome": "credible"},
            )
            invalid = client.post(
                f"/v1/signals/{uuid.uuid4()}/decision",
                headers=headers,
                json={"outcome": "ignore"},
            )
        assert missing.status_code == 404
        assert invalid.status_code == 422
    finally:
        app.dependency_overrides.clear()
        redis_client.close()
        engine.dispose()
