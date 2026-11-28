<!-- Threat model: confidentiality and authenticity against network and database readers; not against compromised endpoints, runtimes, or key custody. -->
# `kibichi-crypto` (Python)

Reviewed primitives are provided by `cryptography`; RFC 9180 HPKE is provided
by `rfc9180`, which uses `cryptography` primitives. The package defines the
shared JSON envelope and algorithm registry used by `@kibichi/crypto-ts`.
HPKE base mode authenticates the ciphertext, not the sender's identity; use
the Ed25519 signature envelope when message origin must also be authenticated.
Recipients must obtain public keys and key IDs through a trusted channel.

The envelope has exactly `{ "v": 1, "alg": "...", "kid": "...", "nonce":
"...", "ct": "..." }`. Binary fields are unpadded base64url. HPKE uses
`DHKEM(X25519, HKDF-SHA256)`, `HKDF-SHA256`, and `ChaCha20-Poly1305`; its
`ct` concatenates the RFC 9180 encapsulated key and ciphertext, and `nonce` is
empty because HPKE derives its nonce. AES-256-GCM field envelopes generate a
fresh 256-bit data key per record, wrap that key with the selected master key,
and include the wrap nonce and wrapped key in a versioned `ct` payload.

Key IDs are explicit and immutable. Rotation means encrypting with a new `kid`
and retaining old keys in the decrypt keyring until old records expire or are
re-encrypted. Key bytes must come from a secure KMS/keystore and must never be
stored alongside ciphertext. The signed envelope uses Ed25519; signatures do
not provide confidentiality.

Run tests with `python -m pip install -e ".[test]"` followed by
`python -m pytest`.
