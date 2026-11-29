# Threat model: verifies interoperability through local subprocesses using disposable test-only keys.
import json
import os
import shutil
import subprocess
from pathlib import Path
import importlib.util

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from kibichi_crypto import (
    AES_256_GCM_ENVELOPE,
    HPKE_X25519_CHACHA20,
    generate_hpke_keypair,
    open_envelope,
    seal,
    sign,
    verify,
)
from kibichi_crypto.registry import (
    HYBRID_ED25519_ML_DSA_65,
    HYBRID_X25519_ML_KEM_768,
    KEM_REGISTRY,
    SIGNER_REGISTRY,
    enable_hybrid_algorithms,
)

NODE = shutil.which("node")
BRIDGE = Path(__file__).resolve().parents[2] / "crypto-ts" / "tests" / "interop.mjs"
pytestmark = pytest.mark.skipif(
    NODE is None, reason="Node.js is required for cross-language tests."
)


def _node(request):
    result = subprocess.run(
        [NODE, str(BRIDGE)],
        input=json.dumps(request),
        capture_output=True,
        check=True,
        text=True,
        env=os.environ.copy(),
    )
    return json.loads(result.stdout)


def _hex(value: bytes) -> str:
    return value.hex()


@pytest.mark.parametrize("alg", [HPKE_X25519_CHACHA20, AES_256_GCM_ENVELOPE])
def test_typescript_encrypts_python_decrypts(alg):
    kid = "processing-v1" if alg == HPKE_X25519_CHACHA20 else "master-v1"
    aad = b"signals.payload"
    plaintext = b"typescript to python"
    if alg == HPKE_X25519_CHACHA20:
        private_key, public_key = generate_hpke_keypair()
        key = public_key
        keyring = {kid: private_key}
    else:
        key = bytes([0x19]) * 32
        keyring = {kid: key}

    envelope = _node(
        {
            "operation": "seal",
            "alg": alg,
            "kid": kid,
            "key": _hex(key),
            "plaintext": _hex(plaintext),
            "aad": _hex(aad),
        }
    )
    assert set(envelope) == {"v", "alg", "kid", "nonce", "ct"} | (
        {"wrapped_key"} if alg == AES_256_GCM_ENVELOPE else set()
    )
    assert open_envelope(envelope, keyring, aad=aad) == plaintext


@pytest.mark.parametrize("alg", [HPKE_X25519_CHACHA20, AES_256_GCM_ENVELOPE])
def test_python_encrypts_typescript_decrypts(alg):
    kid = "processing-v2" if alg == HPKE_X25519_CHACHA20 else "master-v2"
    aad = b"signals.payload"
    plaintext = b"python to typescript"
    if alg == HPKE_X25519_CHACHA20:
        keypair = _node({"operation": "keygen"})
        encryption_key = bytes.fromhex(keypair["publicKey"])
        decryption_key = bytes.fromhex(keypair["privateKey"])
    else:
        encryption_key = bytes([0x29]) * 32
        decryption_key = encryption_key

    envelope = seal(alg, kid, encryption_key, plaintext, aad=aad)
    result = _node(
        {
            "operation": "open",
            "envelope": envelope,
            "key": _hex(decryption_key),
            "aad": _hex(aad),
        }
    )
    assert bytes.fromhex(result["plaintext"]) == plaintext


def test_ed25519_signature_interoperates_between_languages():
    seed = bytes.fromhex(
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
    )
    key = Ed25519PrivateKey.from_private_bytes(seed)
    public_key = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    message = b"cross-language signature"

    python_signature = sign("signing-v1", seed, message)
    assert _node(
        {
            "operation": "verify",
            "envelope": python_signature,
            "key": _hex(public_key),
            "message": _hex(message),
        }
    )["valid"]

    typescript_signature = _node(
        {
            "operation": "sign",
            "kid": "signing-v1",
            "key": _hex(seed),
            "message": _hex(message),
        }
    )
    assert verify(typescript_signature, {"signing-v1": public_key}, message)


def test_hybrid_algorithms_interoperate_between_python_and_typescript():
    if importlib.util.find_spec("oqs") is None or shutil.which("cmake") is None:
        pytest.skip("liboqs and CMake are required for hybrid cross-language tests.")
    try:
        enable_hybrid_algorithms()
    except (FileNotFoundError, RuntimeError) as error:
        pytest.skip(f"liboqs native library is unavailable: {error}")
    kem = KEM_REGISTRY[HYBRID_X25519_ML_KEM_768]
    private_key, public_key = kem.generate_keypair()
    encapsulated = _node(
        {
            "operation": "hybrid_encapsulate",
            "key": _hex(public_key),
        }
    )
    ciphertext = bytes.fromhex(encapsulated["encapsulation"])
    assert bytes.fromhex(encapsulated["sharedSecret"]) == kem.decapsulate(
        private_key,
        ciphertext,
    )

    signer = SIGNER_REGISTRY[HYBRID_ED25519_ML_DSA_65]
    signing_key, verification_key = signer.generate_keypair()
    message = b"cross-language post-quantum signature"
    python_signature = sign(
        "hybrid-test",
        signing_key,
        message,
        alg=HYBRID_ED25519_ML_DSA_65,
    )
    assert _node(
        {
            "operation": "hybrid_verify",
            "envelope": python_signature,
            "key": _hex(verification_key),
            "message": _hex(message),
        }
    )["valid"]

    typescript_signature = _node(
        {
            "operation": "hybrid_sign",
            "kid": "hybrid-test",
            "key": _hex(signing_key),
            "message": _hex(message),
        }
    )
    assert verify(typescript_signature, {"hybrid-test": verification_key}, message)
