<!-- Threat model: confidentiality and authenticity against network and database readers; not against compromised endpoints, runtimes, or key custody. -->
# `@kibichi/crypto-ts`

This package shares the exact JSON envelope and algorithm identifiers with
`kibichi-crypto`. HPKE follows RFC 9180 using the `@hpke` implementation and
the X25519, HKDF-SHA256, and ChaCha20-Poly1305 extensions. AES-256-GCM and
Ed25519 use the Web Crypto API.
HPKE base mode authenticates ciphertext but not the sender's identity; use the
Ed25519 signature envelope when message origin must also be authenticated.
Recipients must obtain public keys and key IDs through a trusted channel.

Envelope binary fields are unpadded base64url. HPKE stores `enc || ciphertext`
in `ct` and leaves `nonce` empty. Database field envelopes create a fresh
data-encryption key per record, wrap it under the master key selected by `kid`,
and store the wrap nonce and wrapped key in the versioned `ct` payload. Rotate
keys by writing with a new key ID and retaining prior IDs in decrypt keyrings
until old data is re-encrypted or retired. Keep key material in a KMS or
platform keystore, separate from ciphertext. Ed25519 signatures authenticate
messages but do not encrypt them.

Use `npm test` from this package to build and run the test suite.
