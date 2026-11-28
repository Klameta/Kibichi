# Encrypted call stream

`services/api` exposes `WS /v1/calls/{id}/stream`. A client sends either JSON
text envelopes or binary CBOR envelopes with `v`, `alg`, `kid`, `seq`, `ts`,
`nonce`, and `ct`. Version 1 accepts `alg: A256GCM`; the key id resolves through
`CALL_STREAM_KEYS_JSON` to an active `api_devices.device_id` and a base64
32-byte AES key. Keep this keyring in secret configuration, not source control.

The AES-GCM key is derived from the configured device key using HKDF-SHA256,
with the call ID and key ID as context. The nonce is exactly 12 bytes and must
be the big-endian sequence number, providing a unique nonce for each sequence
under that call-scoped key. Associated data is canonical UTF-8 JSON of `v`,
`alg`, `kid`, `seq`, and `ts` (sorted keys, compact separators). Timestamps
must be within 30 seconds of server time. The first sequence is zero;
subsequent sequence values must be contiguous. Replayed sequence/nonce and
gaps close the stream with 4409. Malformed or unauthenticated envelopes are
rejected before any audio is queued.

Encrypted plaintext is either:

- WAV audio, 1.5–2.5 seconds, pushed to the `voice.audio` Redis stream as
  `audio_wav_b64`; or
- a JSON metadata frame, `{"type":"metadata","metadata":{...}}`, containing
  `number_type`, `cell_id`, `sector`, and optional AML latitude/longitude.

Metadata can arrive before or after audio. The first metadata frame produces a
score event immediately. Until a calibrated metadata prior or voice-worker
result is available, metadata contributes neutral evidence and the score is
50; audio is queued without blocking on the worker. The API checks
`voice.antispoof.results` during interval rescoring and uses matching available
worker evidence. If that lookup times out, it still records an unscored event
and leaves the signal in the audio queue. Calls are rescored every four
seconds by default (`CALL_SCORE_INTERVAL_SECONDS` accepts 3–5), and each event
is appended to `score_events`. Database triggers prevent later updates or
deletes.

Configure keys as a JSON object in `.env`, for example
`{"simulator-kid":{"device_id":"registered-device","key":"<base64 secret>"}}`.
The `.env.example` value is empty by design. A device must also exist and be
active in `api_devices`.

Install the local replay utility and see `tools/call_simulator/README.md` for
real-time synthetic audio, JSON/CBOR selection, dropped chunks, and delayed
metadata options.
