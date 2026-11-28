import base64
import json

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from call_simulator.protocol import canonical_aad, derive_call_key, encrypt_envelope

KEY = bytes(range(32))
CALL_ID = "789f5be1-ed90-4c33-9ef8-24035789d639"


def _decode_json(value):
    envelope = json.loads(value)
    nonce = base64.urlsafe_b64decode(envelope["nonce"] + "=" * (-len(envelope["nonce"]) % 4))
    ciphertext = base64.urlsafe_b64decode(envelope["ct"] + "=" * (-len(envelope["ct"]) % 4))
    call_key = derive_call_key(KEY, envelope["kid"], CALL_ID)
    plaintext = AESGCM(call_key).decrypt(nonce, ciphertext, canonical_aad(envelope))
    return envelope, plaintext


def test_json_envelope_encrypts_audio_with_authenticated_sequence_fields():
    plaintext = b"synthetic audio chunk"

    encoded = encrypt_envelope("test-kid", KEY, CALL_ID, 12, plaintext)
    envelope, decrypted = _decode_json(encoded)

    assert decrypted == plaintext
    assert envelope["v"] == 1
    assert envelope["alg"] == "A256GCM"
    assert envelope["kid"] == "test-kid"
    assert envelope["seq"] == 12


def test_cbor_envelope_uses_binary_nonce_and_ciphertext():
    import cbor2

    plaintext = b"synthetic audio chunk"
    encoded = encrypt_envelope("test-kid", KEY, CALL_ID, 2, plaintext, "cbor")
    envelope = cbor2.loads(encoded)

    call_key = derive_call_key(KEY, envelope["kid"], CALL_ID)
    decrypted = AESGCM(call_key).decrypt(
        envelope["nonce"],
        envelope["ct"],
        canonical_aad(envelope),
    )

    assert decrypted == plaintext
    assert isinstance(envelope["nonce"], bytes)
    assert isinstance(envelope["ct"], bytes)
