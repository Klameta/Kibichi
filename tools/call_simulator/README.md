# Call stream simulator

Replay a synthetic Piper WAV from `tools/synth` through
`/v1/calls/{id}/stream`. The simulator sends fake telephony metadata and
two-second WAV chunks in real time. It does not use real phone numbers or
subscriber data.

The API keyring is `CALL_STREAM_KEYS_JSON`, formatted as
`{"kid":{"device_id":"registered-device","key":"base64-32-byte-key"}}`.
`kid` must map to an active row in `api_devices`. Keep actual keys in local
secret configuration; `.env.example` contains no usable key.

```powershell
py -m pip install -e "tools/call_simulator"
py -m call_simulator replay --wav data\synthetic\audio\call-000001.wav --kid simulator-kid --key-base64 YOUR_BASE64_KEY
```

Use `--format cbor` for binary CBOR envelopes, `--drop-chunk 1` to omit a
zero-based audio chunk while retaining its sequence number, and
`--late-metadata-seconds 6` to queue audio before sending metadata. Optional
fake AML coordinates use `--aml-latitude` and `--aml-longitude`.

The encrypted envelope uses AES-256-GCM (`alg: A256GCM`). The AES key is
derived per call from the configured device key with HKDF-SHA256 using the
canonical call UUID and key ID as context. Its 12-byte nonce is the big-endian
sequence number, so each contiguous sequence has a unique nonce under that
call-scoped key. Associated data is canonical JSON containing `v`, `alg`,
`kid`, `seq`, and `ts`. Metadata is a separately encrypted JSON payload; audio
payloads are WAV bytes. The first sequence number for a call is zero.
