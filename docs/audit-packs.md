# Audit log and evidence packs

Every signal and score update appends an `audit_log` entry in the same database
transaction as the corresponding write. The entry hashes its canonical JSON
record (sequence, identity, actor, action, timestamp, and payload) with
SHA-256; `prev_hash` links to the previous entry's `payload_hash`. The chain
starts with 64 zeroes. PostgreSQL rejects `UPDATE` and `DELETE` on `audit_log`.

The `audit-verifier` Compose service verifies the chain at startup and nightly
at 00:00 UTC. To run a one-off check, use `python -m audit verify-chain`.
Tampering, sequence gaps, a broken previous hash, or a stale chain head produce
a nonzero result and a critical log entry.

Configure `AUDIT_SIGNING_KEY` as either a base64-encoded 32-byte Ed25519 seed
or an Ed25519 PEM private key. Generate a local development seed with:

```powershell
py -c "import base64,secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
```

An authenticated operator can download
`GET /v1/audit/{signal_id}/pack`. The ZIP has exactly six evidence JSON files
(`signal.json`, `score_events.json`, `decision.json`, `model_versions.json`,
`config_versions.json`, and `transcript.json`), plus `manifest.json`,
`manifest.sig`, and `manifest.pub`. Score events include persisted feature
values and reasons; the transcript contains the cumulative text and available
partial transcripts. Voice-worker partials are persisted in the append-only
`transcripts` table, which is the pack's authoritative source; Redis stream
history is used only when no transcript rows have been saved. The canonical
manifest lists SHA-256 hashes for each evidence file and is signed with
Ed25519.

The ZIP embeds its raw Ed25519 public key so it can be checked offline:

```powershell
py -m audit verify pack.zip
```

This verifies the exact archive contents, evidence hashes, signer fingerprint,
and Ed25519 signature. The embedded key proves pack integrity; to establish the
signer's organizational identity, compare its fingerprint with a trusted
fingerprint distributed out of band.
