from contextlib import ExitStack
import time
import uuid

import fakeredis
from fastapi.testclient import TestClient
import pytest
import sqlalchemy as sa
from sqlalchemy.engine import URL

from kibichi_api.main import app
from kibichi_api.models import metadata, signals
from kibichi_api.realtime import (
    ACCESS_TOKEN_TTL_SECONDS,
    MAX_REPLAY_EVENTS,
    EventBuffer,
    get_engine,
    issue_access_token,
    publish_realtime_event,
    verify_access_token,
)
from kibichi_api.reports import get_redis_client

TOKEN_SECRET = "test-console-secret-longer-than-thirty-two-bytes"


@pytest.fixture
def realtime_client(tmp_path, monkeypatch):
    database_path = tmp_path / "realtime.sqlite3"
    engine = sa.create_engine(
        URL.create("sqlite", database=str(database_path)),
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    metadata.create_all(engine)
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setenv("CONSOLE_TOKEN_SECRET", TOKEN_SECRET)
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_redis_client] = lambda: redis_client
    try:
        with TestClient(app) as client:
            yield client, engine, redis_client
    finally:
        app.dependency_overrides.clear()
        redis_client.close()
        engine.dispose()


def _token(*, now=None, subject="console-user", role="operator"):
    return issue_access_token(
        subject,
        role,
        secret=TOKEN_SECRET,
        now=now,
    )


def _connect(client, token, last_seq=None):
    websocket = client.websocket_connect("/v1/stream")
    websocket.__enter__()
    auth = {"type": "auth", "token": token}
    if last_seq is not None:
        auth["last_seq"] = last_seq
    websocket.send_json(auth)
    return websocket


def test_access_tokens_have_exactly_five_minute_lifetime_and_expire():
    issued_at = 1_800_000_000
    token = _token(now=issued_at)

    assert verify_access_token(token, secret=TOKEN_SECRET, now=issued_at)["exp"] == (
        issued_at + ACCESS_TOKEN_TTL_SECONDS
    )
    with pytest.raises(ValueError, match="expired"):
        verify_access_token(
            token,
            secret=TOKEN_SECRET,
            now=issued_at + ACCESS_TOKEN_TTL_SECONDS,
        )


def test_two_hundred_console_connections_authenticate(realtime_client):
    client, _, _ = realtime_client
    token = _token()

    with ExitStack() as stack:
        sockets = [
            stack.enter_context(client.websocket_connect("/v1/stream"))
            for _ in range(200)
        ]
        for websocket in sockets:
            websocket.send_json({"type": "auth", "token": token})
        acknowledgements = [websocket.receive_json() for websocket in sockets]

    assert len(acknowledgements) == 200
    assert all(message["type"] == "authenticated" for message in acknowledgements)


def test_reconnect_after_large_gap_requests_resync(realtime_client):
    client, _, redis_client = realtime_client
    for index in range(MAX_REPLAY_EVENTS + 1):
        publish_realtime_event(
            redis_client,
            "signal.created",
            {"event": "signal.created", "signal_id": f"signal-{index}"},
        )

    with client.websocket_connect("/v1/stream") as websocket:
        websocket.send_json(
            {
                "type": "auth",
                "token": _token(),
                "last_seq": "0-0",
            }
        )
        response = websocket.receive_json()

    assert response["type"] == "resync"
    assert response["action"] == "GET /v1/signals"
    assert response["latest_seq"] != "0-0"


def test_reconnect_replays_events_in_sequence_order(realtime_client):
    client, _, redis_client = realtime_client
    types = ("signal.created", "score.updated", "decision.made")
    for index, event_type in enumerate(types):
        publish_realtime_event(
            redis_client,
            event_type,
            {"event": event_type, "item": index},
        )

    with client.websocket_connect("/v1/stream") as websocket:
        websocket.send_json(
            {"type": "auth", "token": _token(), "last_seq": "0-0"}
        )
        authenticated = websocket.receive_json()
        events = [websocket.receive_json() for _ in types]

    assert authenticated["type"] == "authenticated"
    assert [event["type"] for event in events] == list(types)
    cursors = [tuple(map(int, event["seq"].split("-"))) for event in events]
    assert cursors == sorted(cursors)
    assert len(set(cursors)) == len(cursors)


def test_pubsub_delivers_live_deltas_in_order(realtime_client):
    client, _, redis_client = realtime_client

    with client.websocket_connect("/v1/stream") as websocket:
        websocket.send_json({"type": "auth", "token": _token()})
        assert websocket.receive_json()["type"] == "authenticated"
        expected_types = ("signal.created", "score.updated", "decision.made")
        for index, event_type in enumerate(expected_types):
            publish_realtime_event(
                redis_client,
                event_type,
                {"event": event_type, "item": index},
            )
        events = [websocket.receive_json() for _ in expected_types]

    assert [event["type"] for event in events] == list(expected_types)
    cursors = [tuple(map(int, event["seq"].split("-"))) for event in events]
    assert cursors == sorted(cursors)


def test_expired_token_closes_stream_unless_reauthenticated(realtime_client):
    client, _, redis_client = realtime_client
    expiring = _token(now=int(time.time()) - 298)

    with client.websocket_connect("/v1/stream") as websocket:
        websocket.send_json({"type": "auth", "token": expiring})
        assert websocket.receive_json()["type"] == "authenticated"
        assert websocket.receive_json()["type"] == "auth_required"
        websocket.send_json({"type": "reauth", "token": _token()})
        assert websocket.receive_json()["type"] == "reauthenticated"

        publish_realtime_event(
            redis_client,
            "signal.created",
            {"event": "signal.created", "signal_id": "after-reauth"},
        )
        assert websocket.receive_json()["signal_id"] == "after-reauth"


def test_expired_token_without_reauthentication_closes_connection(realtime_client):
    client, _, _ = realtime_client
    expiring = _token(now=int(time.time()) - 298)

    with client.websocket_connect("/v1/stream") as websocket:
        websocket.send_json({"type": "auth", "token": expiring})
        assert websocket.receive_json()["type"] == "authenticated"
        assert websocket.receive_json()["type"] == "auth_required"
        assert websocket.receive_json() == {
            "type": "error",
            "code": "token_expired",
        }


def test_backpressure_evicts_transcripts_before_important_events():
    async def exercise_buffer():
        buffer = EventBuffer(capacity=2)
        await buffer.put({"type": "transcript.partial", "seq": "1-0"})
        await buffer.put({"type": "signal.created", "seq": "2-0"})
        await buffer.put({"type": "score.updated", "seq": "3-0"})
        return await buffer.get(), await buffer.get()

    import asyncio

    queued = asyncio.run(exercise_buffer())

    assert [event["type"] for event in queued] == [
        "signal.created",
        "score.updated",
    ]


def test_get_signals_requires_token_and_returns_recent_items(realtime_client):
    client, engine, _ = realtime_client
    with engine.begin() as connection:
        connection.execute(
            sa.insert(signals).values(
                signal_id=str(uuid.uuid4()),
                device_id="console-test-device",
                nonce="console-test-nonce",
                observed_at=sa.func.now(),
                payload={"category": "synthetic"},
                flags=[],
                scoring_evidence=[],
            )
        )

    assert client.get("/v1/signals").status_code == 401
    response = client.get(
        "/v1/signals",
        headers={"Authorization": f"Bearer {_token()}"},
    )

    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["items"][0]["payload"]["category"] == "synthetic"
