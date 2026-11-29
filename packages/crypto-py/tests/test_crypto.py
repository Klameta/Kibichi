# Threat model: exercises standard crypto vectors and rotation semantics using non-production test keys.
import base64

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from kibichi_crypto import (
    AES_256_GCM_ENVELOPE,
    ALGORITHM_REGISTRY,
    ED25519,
    HPKE_X25519_CHACHA20,
    generate_hpke_keypair,
    open_envelope,
    rewrap_data_key,
    seal,
    seal_for_purpose,
    sign,
    verify,
)
from kibichi_crypto.credentials import hash_secret, verify_secret
from kibichi_crypto.policy import (
    CryptoPolicyError,
    load_crypto_policy,
    validate_crypto_policy,
)
from kibichi_crypto.registry import (
    AEAD_REGISTRY,
    ED25519_SIGNER,
    HASH_REGISTRY,
    HPKE_X25519_KEM,
    KEM_REGISTRY,
    SHA_256,
    SIGNER_REGISTRY,
)
from rfc9180 import AEADID, HPKE, KDFID, KEMID
from rfc9180.exceptions import OpenError


def _hex(value: str) -> bytes:
    return bytes.fromhex(value)


def test_rfc9180_chacha20_poly1305_known_answer_vector():
    hpke = HPKE(
        KEMID.DHKEM_X25519_HKDF_SHA256,
        KDFID.HKDF_SHA256,
        AEADID.CHACHA20_POLY1305,
    )
    plaintext = hpke.open_base(
        _hex("1afa08d3dec047a643885163f1180476fa7ddb54c6a8029ea33f95796bf2ac4a"),
        _hex("8057991eef8f1f1af18f4a9491d16a1ce333f695d4db8e38da75975c4478e0fb"),
        _hex("4f6465206f6e2061204772656369616e2055726e"),
        _hex("436f756e742d30"),
        _hex(
            "1c5250d8034ec2b784ba2cfd69dbdb8af406cfe3ff938e131f0def8c8b60b4db"
            "21993c62ce81883d2dd1b51a28"
        ),
    )
    assert plaintext == _hex(
        "4265617574792069732074727574682c20747275746820626561757479"
    )


def test_aes_256_gcm_nist_known_answer_vector():
    ciphertext = AESGCM(bytes(32)).encrypt(bytes(12), bytes(16), None)
    assert ciphertext.hex() == (
        "cea7403d4d606b6e074ec5d3baf39d18d0d1c8a799996bf0265b98b5d48ab919"
    )


def test_ed25519_rfc8032_known_answer_vector():
    seed = _hex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    key = Ed25519PrivateKey.from_private_bytes(seed)
    public_key = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    signature = key.sign(b"")
    assert (
        public_key.hex()
        == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    )
    assert signature.hex() == (
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )


@pytest.mark.parametrize("alg", [HPKE_X25519_CHACHA20, AES_256_GCM_ENVELOPE])
def test_envelopes_authenticate_aad_and_round_trip(alg):
    plaintext = b"synthetic database field"
    aad = b"signals.payload"
    kid = "rotate-v1"
    if alg == HPKE_X25519_CHACHA20:
        private_key, public_key = generate_hpke_keypair()
        encryption_key, decryption_keys = public_key, {kid: private_key}
    else:
        encryption_key = bytes(range(32))
        decryption_keys = {kid: encryption_key}
    envelope = seal(alg, kid, encryption_key, plaintext, aad=aad)
    expected_fields = {"v", "alg", "kid", "nonce", "ct"}
    if alg == AES_256_GCM_ENVELOPE:
        expected_fields.add("wrapped_key")
    assert set(envelope) == expected_fields
    assert envelope["v"] == 2
    assert open_envelope(envelope, decryption_keys, aad=aad) == plaintext
    with pytest.raises((InvalidTag, OpenError)):
        open_envelope(envelope, decryption_keys, aad=b"wrong")


def test_master_key_rotation_reads_old_records_and_writes_with_current_key():
    old_key = bytes([1]) * 32
    current_key = bytes([2]) * 32
    old_envelope = seal(AES_256_GCM_ENVELOPE, "master-2025", old_key, b"old record")
    current_envelope = seal(
        AES_256_GCM_ENVELOPE, "master-2026", current_key, b"new record"
    )
    keyring = {"master-2025": old_key, "master-2026": current_key}

    assert open_envelope(old_envelope, keyring) == b"old record"
    assert open_envelope(current_envelope, keyring) == b"new record"
    with pytest.raises(ValueError, match="No decryption key"):
        open_envelope(old_envelope, {"master-2026": current_key})


def test_legacy_aes_envelope_remains_readable():
    key = bytes([7]) * 32
    handler = ALGORITHM_REGISTRY[AES_256_GCM_ENVELOPE]
    nonce, ciphertext = handler.seal("master-v1", key, b"legacy record", b"")
    legacy = {
        "v": 1,
        "alg": AES_256_GCM_ENVELOPE,
        "kid": "master-v1",
        "nonce": base64.urlsafe_b64encode(nonce).decode().rstrip("="),
        "ct": base64.urlsafe_b64encode(ciphertext).decode().rstrip("="),
    }

    assert open_envelope(legacy, {"master-v1": key}) == b"legacy record"

    rotated_key = bytes([8]) * 32
    upgraded = rewrap_data_key(legacy, key, "master-v2", rotated_key)
    assert upgraded["v"] == 2
    assert upgraded["wrapped_key"]["payload_v"] == 1
    old_ciphertext = base64.urlsafe_b64decode(legacy["ct"] + "===")
    new_ciphertext = base64.urlsafe_b64decode(upgraded["ct"] + "===")
    assert new_ciphertext == old_ciphertext[61:]
    assert open_envelope(upgraded, {"master-v2": rotated_key}) == b"legacy record"


def test_wrapped_key_metadata_is_versioned_and_rewrapable():
    old_key = bytes([1]) * 32
    new_key = bytes([2]) * 32
    envelope = seal(AES_256_GCM_ENVELOPE, "master-old", old_key, b"payload")
    wrapped_key = envelope["wrapped_key"]
    assert wrapped_key["v"] == 2
    assert wrapped_key["alg"] == "AES-256-GCM-KEY-WRAP"
    assert wrapped_key["kid"] == "master-old"

    updated = rewrap_data_key(envelope, old_key, "master-new", new_key)
    assert updated["ct"] == envelope["ct"]
    assert updated["nonce"] == envelope["nonce"]
    assert open_envelope(updated, {"master-new": new_key}) == b"payload"
    malformed = {
        **envelope,
        "wrapped_key": {**wrapped_key, "unexpected": "field"},
    }
    with pytest.raises(ValueError, match="Wrapped-key fields"):
        open_envelope(malformed, {"master-old": old_key})


def test_ed25519_signed_envelope_verifies_only_for_matching_key_and_message():
    seed = _hex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    public_key = _hex(
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    )
    message = b"signed payload"
    envelope = sign("signing-v1", seed, message)

    assert envelope["alg"] == ED25519
    assert verify(envelope, {"signing-v1": public_key}, message)
    assert not verify(envelope, {"signing-v1": public_key}, b"changed")
    assert not verify(envelope, {"other-key": public_key}, message)


def test_typed_default_registries_round_trip_and_hash_known_answer():
    kem = KEM_REGISTRY[HPKE_X25519_KEM]
    private_key, public_key = kem.generate_keypair()
    encapsulation, sender_secret = kem.encapsulate(public_key)
    assert kem.decapsulate(private_key, encapsulation) == sender_secret

    signer = SIGNER_REGISTRY[ED25519_SIGNER]
    signer_private, signer_public = signer.generate_keypair()
    signature = signer.sign(signer_private, b"registry message")
    assert signer.verify(signer_public, b"registry message", signature)
    assert not signer.verify(signer_public, b"tampered", signature)

    aead = AEAD_REGISTRY["AES-256-GCM"]
    nonce, ciphertext = aead.encrypt(bytes(32), b"registry payload", b"field")
    assert aead.decrypt(bytes(32), nonce, ciphertext, b"field") == b"registry payload"
    assert HASH_REGISTRY[SHA_256].digest(b"abc").hex() == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_crypto_policy_rejects_unregistered_and_weak_algorithms():
    policy = load_crypto_policy()
    validate_crypto_policy(policy)
    policy["purposes"]["signatures"]["active"] = ["RSA-2048"]
    with pytest.raises(CryptoPolicyError, match="Weak or disabled"):
        validate_crypto_policy(policy)

    policy["features"]["rsa_compatibility"] = True
    with pytest.raises(CryptoPolicyError, match="not registered"):
        validate_crypto_policy(policy)


def test_stored_secrets_use_argon2id_verifiers():
    encoded = hash_secret("synthetic-test-secret")
    assert encoded.startswith("$argon2id$")
    assert verify_secret(encoded, "synthetic-test-secret")
    assert not verify_secret(encoded, "wrong-secret")


def test_policy_algorithm_swap_keeps_old_envelopes_readable():
    policy = load_crypto_policy()
    old_key = bytes([3]) * 32
    old_envelope = seal_for_purpose(
        "data_at_rest",
        "master-old",
        old_key,
        b"old data",
        policy=policy,
    )
    private_key, public_key = generate_hpke_keypair()
    policy["purposes"]["data_at_rest"]["envelope_alg"] = HPKE_X25519_CHACHA20
    validate_crypto_policy(policy)
    new_envelope = seal_for_purpose(
        "data_at_rest",
        "transport-current",
        public_key,
        b"new data",
        policy=policy,
    )

    assert old_envelope["alg"] == AES_256_GCM_ENVELOPE
    assert new_envelope["alg"] == HPKE_X25519_CHACHA20
    assert open_envelope(old_envelope, {"master-old": old_key}) == b"old data"
    assert (
        open_envelope(new_envelope, {"transport-current": private_key}) == b"new data"
    )
