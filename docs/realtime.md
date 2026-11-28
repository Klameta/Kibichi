# Console realtime stream

The console connects to `WS /v1/stream` and authenticates in its first JSON
frame:

```json
{"type":"auth","token":"<five-minute-access-token>","last_seq":"0-0"}
```

Tokens are HMAC-SHA256 signed with `CONSOLE_TOKEN_SECRET` (at least 32 bytes)
and contain a subject, one of `operator`, `supervisor`, or `admin`, and an
exact five-minute lifetime. The trusted console login/authentication layer
issues them with `kibichi_api.realtime.issue_access_token(subject, role)`;
there is intentionally no unauthenticated token-minting HTTP endpoint. The
token secret must remain server-side. The WebSocket sends `auth_required`
before expiry. The client refreshes through its trusted auth layer and sends
`{"type":"reauth","token":"<new-token>"}`. Re-authentication must preserve the
same subject and role; expired or unrefreshed sessions are closed.

The server subscribes to Redis Pub/Sub channels `signal.created`,
`score.updated`, `decision.made`, and `transcript:*`. Producers append each
event to the bounded `realtime:events` Redis Stream before publishing the
notification. The stream ID is the event `seq` and reconnect cursor; clients
should persist the last received value and send it as `last_seq`. Replay is
ordered. More than 100 pending events, or a cursor older than retained history,
returns:

```json
{"type":"resync","action":"GET /v1/signals","latest_seq":"..."}
```

After resync, the console fetches `GET /v1/signals` with the same bearer token
and reconnects using the latest cursor returned by the stream. The listing is
newest-first and accepts `limit` from 1 to 500.

The server sends a heartbeat every 20 seconds. Each connection has a bounded
outbound queue: pending transcript partials are discarded first under
backpressure, while `signal.created` and other non-transcript events are
preserved and backpressure is applied to their producer loop.
