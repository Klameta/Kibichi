from __future__ import annotations

import asyncio
import base64
from collections import deque
from contextlib import suppress
from datetime import timezone
import hashlib
import hmac
import json
import logging
import os
import re
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, WebSocket
from redis import Redis
from redis.exceptions import RedisError
import sqlalchemy as sa
from sqlalchemy.engine import Engine
from starlette.websockets import WebSocketDisconnect

from .models import signals
from .reports import get_engine, get_redis_client

router = APIRouter()
logger = logging.getLogger(__name__)

ACCESS_TOKEN_TTL_SECONDS = 300
AUTH_HANDSHAKE_TIMEOUT_SECONDS = 5
REAUTH_NOTICE_SECONDS = 30
HEARTBEAT_INTERVAL_SECONDS = 20
MAX_REPLAY_EVENTS = 100
MAX_EVENT_HISTORY = 10_000
MAX_REDIS_MESSAGE_BYTES = int(
    os.environ.get("MAX_REDIS_MESSAGE_BYTES", str(4 * 1024 * 1024))
)
EVENT_STREAM = "realtime:events"
TRANSCRIPT_CHANNEL_PATTERN = "transcript:*"
EVENT_CHANNELS = ("signal.created", "score.updated", "decision.made")
CONSOLE_ROLES = frozenset({"operator", "supervisor", "admin"})
_CURSOR_PATTERN = re.compile(r"^(0|[1-9]\d*)-(0|[1-9]\d*)$")


class AccessTokenError(ValueError):
    pass


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _token_secret(secret: str | bytes | None = None) -> bytes:
    if secret is None:
        secret = os.environ.get("CONSOLE_TOKEN_SECRET", "")
    encoded = secret.encode("utf-8") if isinstance(secret, str) else secret
    if not isinstance(encoded, bytes) or len(encoded) < 32:
        raise AccessTokenError("CONSOLE_TOKEN_SECRET must contain at least 32 bytes.")
    return encoded


def issue_access_token(
    subject: str,
    role: str,
    *,
    secret: str | bytes | None = None,
    now: int | None = None,
) -> str:
    if not subject or len(subject) > 256:
        raise AccessTokenError("Token subject must contain 1–256 characters.")
    if role not in CONSOLE_ROLES:
        raise AccessTokenError("Token role is not permitted for the console.")
    issued_at = int(time.time()) if now is None else int(now)
    header = _b64url_encode(
        json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode()
    )
    claims = _b64url_encode(
        json.dumps(
            {
                "sub": subject,
                "role": role,
                "iat": issued_at,
                "exp": issued_at + ACCESS_TOKEN_TTL_SECONDS,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    signature = hmac.new(_token_secret(secret), signing_input, hashlib.sha256).digest()
    return f"{header}.{claims}.{_b64url_encode(signature)}"


def verify_access_token(
    token: str,
    *,
    secret: str | bytes | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    try:
        if not isinstance(token, str) or len(token) > 4096:
            raise AccessTokenError("Access token is malformed.")
        header_part, claims_part, signature_part = token.split(".")
        signing_input = f"{header_part}.{claims_part}".encode("ascii")
        signature = _b64url_decode(signature_part)
        expected = hmac.new(
            _token_secret(secret),
            signing_input,
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(signature, expected):
            raise AccessTokenError("Access token signature is invalid.")
        header = json.loads(_b64url_decode(header_part))
        claims = json.loads(_b64url_decode(claims_part))
        if header != {"alg": "HS256", "typ": "JWT"} or not isinstance(claims, dict):
            raise AccessTokenError("Access token header or claims are invalid.")
        subject = claims.get("sub")
        role = claims.get("role")
        issued_at = claims.get("iat")
        expires_at = claims.get("exp")
        if (
            not isinstance(subject, str)
            or not subject
            or role not in CONSOLE_ROLES
            or type(issued_at) is not int
            or type(expires_at) is not int
            or expires_at - issued_at != ACCESS_TOKEN_TTL_SECONDS
        ):
            raise AccessTokenError("Access token claims are invalid.")
        current_time = int(time.time()) if now is None else int(now)
        if issued_at > current_time + 30:
            raise AccessTokenError("Access token was issued in the future.")
        if expires_at <= current_time:
            raise AccessTokenError("Access token has expired.")
        return claims
    except AccessTokenError:
        raise
    except (ValueError, TypeError, UnicodeError, json.JSONDecodeError) as error:
        raise AccessTokenError("Access token is malformed.") from error


def publish_realtime_event(
    redis_client: Redis,
    channel: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    event_type = event.get("event") or event.get("type") or channel
    if channel not in EVENT_CHANNELS and not channel.startswith("transcript:"):
        raise ValueError(f"Unsupported realtime event channel: {channel}")
    stored_event = dict(event)
    stored_event["event"] = event_type
    stored_event["type"] = event_type
    encoded = json.dumps(
        stored_event,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    size_guard = {**stored_event, "seq": "0" * 32}
    encoded_size_guard = json.dumps(
        size_guard,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    max_message_bytes = int(
        os.environ.get("MAX_REDIS_MESSAGE_BYTES", str(MAX_REDIS_MESSAGE_BYTES))
    )
    if len(encoded_size_guard.encode("utf-8")) > max_message_bytes:
        raise ValueError(f"Realtime event exceeds the {max_message_bytes}-byte limit.")
    cursor = redis_client.xadd(
        EVENT_STREAM,
        {"event": encoded},
        maxlen=MAX_EVENT_HISTORY,
        approximate=True,
    )
    cursor = cursor.decode("ascii") if isinstance(cursor, bytes) else str(cursor)
    published_event = {**stored_event, "seq": cursor}
    redis_client.publish(
        channel,
        json.dumps(
            published_event,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
    )
    return published_event


def _decode_redis_text(value: Any) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _stream_event(entry_id: Any, fields: dict[Any, Any]) -> dict[str, Any]:
    raw_event = fields.get("event", fields.get(b"event"))
    if raw_event is None:
        raise ValueError("Realtime stream entry is missing its event payload.")
    event = json.loads(_decode_redis_text(raw_event))
    if not isinstance(event, dict):
        raise ValueError("Realtime event payload must be an object.")
    event["seq"] = _decode_redis_text(entry_id)
    return event


def _cursor_tuple(cursor: str) -> tuple[int, int]:
    if not isinstance(cursor, str) or not _CURSOR_PATTERN.fullmatch(cursor):
        raise ValueError("last_seq must be a Redis stream sequence such as '0-0'.")
    milliseconds, ordinal = cursor.split("-", 1)
    return int(milliseconds), int(ordinal)


def _latest_cursor(redis_client: Redis) -> str:
    latest = redis_client.xrevrange(EVENT_STREAM, count=1)
    return _decode_redis_text(latest[0][0]) if latest else "0-0"


def _replay_events(redis_client: Redis, last_seq: str) -> list[dict[str, Any]]:
    entries = redis_client.xrange(
        EVENT_STREAM,
        min=f"({last_seq}",
        max="+",
        count=MAX_REPLAY_EVENTS + 1,
    )
    if len(entries) > MAX_REPLAY_EVENTS:
        raise OverflowError("Realtime replay exceeds the configured event window.")
    stream_length = redis_client.xlen(EVENT_STREAM)
    oldest = redis_client.xrange(EVENT_STREAM, count=1)
    if (
        stream_length >= MAX_EVENT_HISTORY
        and oldest
        and _cursor_tuple(last_seq) < _cursor_tuple(_decode_redis_text(oldest[0][0]))
    ):
        raise OverflowError("Requested realtime cursor predates retained history.")
    return [_stream_event(entry_id, fields) for entry_id, fields in entries]


def _new_stream_events(redis_client: Redis, last_seq: str) -> list[dict[str, Any]]:
    streams = redis_client.xread({EVENT_STREAM: last_seq}, count=MAX_REPLAY_EVENTS)
    if not streams:
        return []
    return [
        _stream_event(entry_id, fields)
        for _, entries in streams
        for entry_id, fields in entries
    ]


class EventBuffer:
    def __init__(self, capacity: int = 64):
        if capacity < 1:
            raise ValueError("Event buffer capacity must be positive.")
        self.capacity = capacity
        self._items: deque[dict[str, Any] | None] = deque()
        self._condition = asyncio.Condition()

    async def put(self, event: dict[str, Any] | None) -> bool:
        async with self._condition:
            if (
                event is not None
                and event.get("type") == "transcript.partial"
                and len(self._items) >= self.capacity
            ):
                return False
            while len(self._items) >= self.capacity:
                transcript_index = next(
                    (
                        index
                        for index, queued in enumerate(self._items)
                        if queued is not None and queued.get("type") == "transcript.partial"
                    ),
                    None,
                )
                if transcript_index is not None:
                    del self._items[transcript_index]
                    break
                await self._condition.wait()
            self._items.append(event)
            self._condition.notify_all()
            return True

    async def get(self) -> dict[str, Any] | None:
        async with self._condition:
            await self._condition.wait_for(lambda: bool(self._items))
            event = self._items.popleft()
            self._condition.notify_all()
            return event


def _bearer_claims(authorization: str | None) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="A bearer access token is required.")
    try:
        return verify_access_token(authorization[7:])
    except AccessTokenError as error:
        raise HTTPException(status_code=401, detail=str(error)) from error


@router.get("/v1/signals")
def list_signals(
    authorization: str | None = Header(default=None, alias="Authorization"),
    limit: int = Query(default=100, ge=1, le=500),
    engine: Engine = Depends(get_engine),
):
    _bearer_claims(authorization)
    with engine.connect() as connection:
        rows = connection.execute(
            sa.select(
                signals.c.signal_id,
                signals.c.device_id,
                signals.c.observed_at,
                signals.c.received_at,
                signals.c.payload,
                signals.c.flags,
                signals.c.scoring_evidence,
            )
            .order_by(signals.c.received_at.desc(), signals.c.signal_id.desc())
            .limit(limit)
        ).mappings()
        items = []
        for row in rows:
            item = dict(row)
            for field in ("observed_at", "received_at"):
                value = item[field]
                if value.tzinfo is None:
                    value = value.replace(tzinfo=timezone.utc)
                else:
                    value = value.astimezone(timezone.utc)
                item[field] = value.isoformat(timespec="microseconds")
            items.append(item)
    return {"items": items, "count": len(items)}


async def _writer(websocket: WebSocket, buffer: EventBuffer) -> None:
    while True:
        event = await buffer.get()
        if event is None:
            return
        await websocket.send_json(event)


async def _initial_auth(websocket: WebSocket) -> tuple[dict[str, Any], str | None]:
    message = await asyncio.wait_for(
        websocket.receive_json(),
        timeout=AUTH_HANDSHAKE_TIMEOUT_SECONDS,
    )
    if not isinstance(message, dict) or message.get("type") != "auth":
        raise AccessTokenError("First stream message must authenticate.")
    token = message.get("token")
    claims = verify_access_token(token)
    last_seq = message.get("last_seq")
    if last_seq is not None:
        try:
            _cursor_tuple(last_seq)
        except ValueError as error:
            raise AccessTokenError(str(error)) from error
    return claims, last_seq


@router.websocket("/v1/stream")
async def stream_console(
    websocket: WebSocket,
    redis_client: Redis = Depends(get_redis_client),
):
    await websocket.accept()
    pubsub = None
    writer_task = None
    buffer = EventBuffer()
    try:
        claims, last_seq = await _initial_auth(websocket)
        starting_cursor = await asyncio.to_thread(_latest_cursor, redis_client)
        cursor = last_seq if last_seq is not None else starting_cursor
        if last_seq is not None and _cursor_tuple(last_seq) > _cursor_tuple(starting_cursor):
            raise AccessTokenError("last_seq is ahead of the event stream.")

        pubsub = redis_client.pubsub()
        pubsub.subscribe(*EVENT_CHANNELS)
        pubsub.psubscribe(TRANSCRIPT_CHANNEL_PATTERN)
        while pubsub.get_message(ignore_subscribe_messages=True, timeout=0):
            pass

        latest_cursor = await asyncio.to_thread(_latest_cursor, redis_client)
        if last_seq is not None:
            if _cursor_tuple(last_seq) > _cursor_tuple(latest_cursor):
                raise AccessTokenError("last_seq is ahead of the event stream.")
            try:
                replay = await asyncio.to_thread(_replay_events, redis_client, last_seq)
            except OverflowError:
                await websocket.send_json(
                    {
                        "type": "resync",
                        "action": "GET /v1/signals",
                        "latest_seq": latest_cursor,
                    }
                )
                await websocket.close(code=4409, reason="resync_required")
                return
            cursor = last_seq
        else:
            try:
                replay = await asyncio.to_thread(_replay_events, redis_client, cursor)
            except OverflowError:
                await websocket.send_json(
                    {
                        "type": "resync",
                        "action": "GET /v1/signals",
                        "latest_seq": latest_cursor,
                    }
                )
                await websocket.close(code=4409, reason="resync_required")
                return

        await websocket.send_json(
            {
                "type": "authenticated",
                "expires_at": claims["exp"],
                "seq": cursor,
            }
        )
        writer_task = asyncio.create_task(_writer(websocket, buffer))
        for event in replay:
            cursor = event["seq"]
            await buffer.put(event)

        last_heartbeat = time.monotonic()
        reauth_notified = False
        while True:
            now = int(time.time())
            if now >= claims["exp"]:
                await buffer.put({"type": "error", "code": "token_expired"})
                await buffer.put(None)
                await writer_task
                writer_task = None
                await websocket.close(code=4401, reason="token_expired")
                return
            if (
                not reauth_notified
                and claims["exp"] - now <= REAUTH_NOTICE_SECONDS
            ):
                await buffer.put({"type": "auth_required", "expires_at": claims["exp"]})
                reauth_notified = True

            try:
                incoming = await asyncio.wait_for(
                    websocket.receive_json(),
                    timeout=0.05,
                )
            except asyncio.TimeoutError:
                incoming = None
            except WebSocketDisconnect:
                return

            if incoming is not None:
                if not isinstance(incoming, dict):
                    await buffer.put({"type": "error", "code": "invalid_message"})
                    continue
                message_type = incoming.get("type")
                if message_type == "reauth":
                    try:
                        refreshed_claims = verify_access_token(incoming.get("token"))
                    except AccessTokenError:
                        await buffer.put({"type": "error", "code": "invalid_token"})
                        continue
                    if (
                        refreshed_claims["sub"] != claims["sub"]
                        or refreshed_claims["role"] != claims["role"]
                    ):
                        await buffer.put({"type": "error", "code": "identity_changed"})
                        continue
                    claims = refreshed_claims
                    reauth_notified = False
                    await buffer.put(
                        {
                            "type": "reauthenticated",
                            "expires_at": claims["exp"],
                            "seq": cursor,
                        }
                    )
                elif message_type == "pong":
                    pass
                else:
                    await buffer.put({"type": "error", "code": "unknown_message"})

            if pubsub.get_message(ignore_subscribe_messages=True, timeout=0):
                new_events = await asyncio.to_thread(
                    _new_stream_events,
                    redis_client,
                    cursor,
                )
                for event in new_events:
                    cursor = event["seq"]
                    await buffer.put(event)

            if time.monotonic() - last_heartbeat >= HEARTBEAT_INTERVAL_SECONDS:
                await buffer.put({"type": "heartbeat", "seq": cursor})
                last_heartbeat = time.monotonic()
            if writer_task.done():
                await writer_task
                return
    except (AccessTokenError, asyncio.TimeoutError):
        with suppress(Exception):
            await websocket.send_json({"type": "error", "code": "unauthorized"})
            await websocket.close(code=4401, reason="unauthorized")
    except RedisError:
        logger.exception("Realtime Redis operation failed.")
        with suppress(Exception):
            await websocket.send_json({"type": "error", "code": "service_unavailable"})
            await websocket.close(code=1011, reason="service_unavailable")
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Unexpected realtime stream failure.")
        with suppress(Exception):
            await websocket.close(code=1011, reason="internal_error")
    finally:
        if pubsub is not None:
            with suppress(Exception):
                pubsub.close()
        if writer_task is not None:
            writer_task.cancel()
            with suppress(asyncio.CancelledError, WebSocketDisconnect):
                await writer_task
