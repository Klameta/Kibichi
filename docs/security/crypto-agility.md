# Cryptographic agility

## Threat and scope

Encrypted payloads can be collected today and retained until a future cryptanalytic or quantum capability can decrypt them ("harvest now, decrypt later"). This matters for information whose confidentiality lifetime is longer than the expected life of its current public-key algorithm. Crypto agility reduces the cost of changing algorithms; it does not protect a compromised endpoint, key store, or runtime, and it does not make the optional hybrid composition a standardized protocol.

The application continues to use the current classical defaults. Post-quantum algorithms are disabled unless the feature flags in `config/crypto.yaml` are deliberately enabled. NIST finalized ML-KEM in FIPS 203 and ML-DSA in FIPS 204; the X25519-plus-ML-KEM and Ed25519-plus-ML-DSA compositions in this repository are project-defined and are **not** claimed to be standardized hybrid protocols. Review the current [FIPS 203](https://csrc.nist.gov/pubs/fips/203/final) and [FIPS 204](https://csrc.nist.gov/pubs/fips/204/final) publications before enabling them.

## Registry and envelopes

`packages/crypto-py/src/kibichi_crypto/registry.py` and `packages/crypto-ts/src/registry.ts` provide the `Kem`, `Signer`, `Aead`, and hash interfaces. The default registrations are X25519 HPKE (RFC 9180, ChaCha20-Poly1305), AES-256-GCM, Ed25519, and SHA-256. Callers select an algorithm identifier; an unregistered identifier fails closed. The policy validator rejects weak or disabled algorithms at API startup.

New writes use version-2 envelopes with `v`, `alg`, and `kid`; readers retain support for version 1. AES-GCM envelopes keep the wrapped data key separate from the payload ciphertext. `rewrap_data_key` can replace the wrapping key without decrypting payload data. When a legacy version-1 envelope is upgraded, `wrapped_key.payload_v: 1` preserves the old payload AAD interpretation; the ciphertext bytes themselves are not rewritten. Envelopes, key columns, HTTP signatures, and stream messages do not impose classical key/signature byte lengths, while algorithm-specific parsers still validate their own encodings.

The opt-in hybrid KEM combines the X25519 and ML-KEM shared secrets with HKDF-SHA256. The opt-in hybrid signer requires both Ed25519 and ML-DSA-65 verification. Python uses the optional `liboqs-python==0.16.0.2` extra; TypeScript uses `@noble/post-quantum` 0.7.1. **TODO(confirm):** validate the precise deployed library/API versions and platform support before enabling hybrid mode. The Python cross-language hybrid test is skipped when liboqs is unavailable.

Classical tests use RFC/NIST known-answer vectors. The TypeScript PQ tests pin deterministic output fingerprints for ML-KEM-768 and ML-DSA-65; these are project regression vectors, not independent NIST CAVP vectors. **TODO(confirm):** add/verify official FIPS 203/204 validation vectors for the exact library builds before production enablement.

FIPS parameter-set sizes are 1,184-byte ML-KEM-768 public keys and 1,088-byte encapsulations, plus 1,952-byte ML-DSA-65 public keys and 3,309-byte signatures. The implementation frames hybrid components with length prefixes. In the Node benchmark below, the resulting hybrid public key was 1,224 bytes, encapsulation 1,128 bytes, and signature 3,381 bytes.

## Policy and credential verifiers

`config/crypto.yaml` selects active algorithms by purpose, accepted legacy identifiers, sunset dates, feature flags, and configurable HTTP, WebSocket, audio, and Redis limits. The dates currently set to `2027-12-31` are placeholders (**TODO(confirm)**), not approved deprecation commitments. RSA is unavailable unless the compatibility flag is enabled; enabling it still requires a registered reviewed implementation.

`kibichi_crypto.credentials.hash_secret` and `verify_secret` use Argon2id for stored password or API-secret verifiers. No password-verification flow currently exists in the application, so these helpers do not change current authentication behavior. Existing in-memory bearer-token MACs are not password hashes and must not be stored as plain SHA digests.

## Adding an algorithm

1. Select a maintained library with a documented API, supported platforms, known-answer vectors, and a published license. Do not implement primitives in application code.
2. Implement the matching registry interface in both language packages where a maintained client implementation exists. Keep framing, domain separation, HKDF inputs, envelope identifiers, and error behavior identical across languages.
3. Add the identifier to policy only after the implementation is registered. Unknown identifiers and disabled feature flags must continue to fail closed.
4. Add published known-answer tests, cross-language tests, tamper tests, size-boundary tests, and a benchmark. Record any draft or project-defined composition as such.
5. Keep old readers until the data migration and accepted-legacy sunset are complete. Never remove an old key while records still reference its `kid`.

## Rotation and rewrapping runbook

1. Back up PostgreSQL and securely provision the old and new master keys. The keyring is supplied as `CRYPTO_MASTER_KEYS_JSON`, a JSON object mapping each `kid` to base64-encoded 32-byte AES keys. `CRYPTO_MASTER_KEYS_JSON` and `DATABASE_URL` are required for `tools/rewrap_keys.py`.
2. Set `data_at_rest.active_kid` in `config/crypto.yaml` to the new key ID, and make sure that key is present in the keyring. Preserve old key entries until verification is complete.
3. If an envelope was created with external AAD, set `CRYPTO_ENVELOPE_AAD` to the exact same value. The tool cannot infer external AAD and fails authentication rather than guessing.
4. Run `python tools/rewrap_keys.py`. It records phase/cursor state in `crypto_rewrap_state`, logs each batch to the append-only audit log, and is safe to resume. Use `--batch-size` and `--rate-limit-per-second` to tune the maintenance window; `--restart` rescans from the beginning.
5. Verify the resulting data with the normal readers and retain old keys until no legacy `kid` references remain. Rewrapping never decrypts or rewrites payload ciphertext.

Audit-chain entries and evidence packs can carry multiple versioned signatures during rotation. Configure `AUDIT_SIGNING_KEYS_JSON` as a JSON object keyed by `kid`, where each value includes `alg`, base64 `private_key`, and base64 `public_key`. Configure `AUDIT_VERIFY_KEYS_JSON` as a JSON object mapping each `kid` to a base64 public key when verifying database-chain signatures. Existing single Ed25519 `AUDIT_SIGNING_KEY` configuration remains supported for signing.

Evidence-pack verification checks signatures against public keys carried in the pack. This proves internal integrity, but the pack's included keys are not an identity trust anchor; compare the listed signer fingerprint with a separately trusted key source when signer identity matters.

Device-key rotation retains one optional previous public key in `api_devices`. A device may submit a single known signature or a `signatures` array in its base64url `X-Device-Signature` header; every included signature must match a stored key and verify. Keep the previous key only for the approved transition window, then remove it through a separately reviewed key lifecycle operation.

## Measurements

`npm run benchmark --workspace @kibichi/crypto-ts` measures 25 iterations by default and prints the current machine's runtime, median operation latency, and byte sizes. One run in the current Windows worktree on Node v20.19.6 measured:

| Operation | Classical median | Hybrid median | Hybrid wire size | Increase |
|---|---:|---:|---:|---:|
| KEM encapsulation | 4.025 ms, 32 bytes | 4.377 ms, 1,128 bytes | +1,096 bytes | 35.25× encapsulation bytes |
| Signature | 0.565 ms, 64 bytes | 6.734 ms, 3,381 bytes | +3,317 bytes | 52.83× signature bytes |
| Public key | 32 bytes | 1,224 bytes | +1,192 bytes | 38.25× |

These are a local smoke benchmark, not a production performance claim: CPU model, power state, and workload profile were not captured (**TODO(confirm)**). Latency is an observed median, not a service-level objective.

## Decision log

- **Context:** The current classical defaults are efficient and interoperable, but long-lived encrypted data may face harvest-now-decrypt-later risk. An algorithm change should not require application callers to be rewritten.
- **Decision:** Keep the existing classical defaults, add versioned registry-based envelopes and legacy readers, and provide opt-in hybrid implementations behind explicit policy flags.
- **Rejected alternative:** Replace the defaults immediately with a single post-quantum algorithm. That would change behavior before client/server interoperability and deployment support are established, and would remove the requested ability to read existing records during migration.
- **Cost:** The measured hybrid wire formats add 1,096 bytes per KEM encapsulation and 3,317 bytes per signature in this benchmark, and signing/encapsulation medians increased from 0.565/4.025 ms to 6.734/4.377 ms. The hybrid libraries add an optional server dependency; infrastructure and migration labor costs have not been measured (**TODO(confirm)**).
- **Review trigger:** Reassess before the placeholder `2027-12-31` sunset date, on any NIST or selected-library security/status change, or if the production p95 crypto latency exceeds 50 ms for a 1 KiB payload (**TODO(confirm): approve the date and latency threshold**).
