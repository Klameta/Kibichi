from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from typing import Protocol

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from rfc9180 import DHKEM_X25519

HPKE_X25519_KEM = "DHKEM-X25519-HKDF-SHA256"
AES_256_GCM = "AES-256-GCM"
CHACHA20_POLY1305 = "CHACHA20-POLY1305"
SHA_256 = "SHA-256"
ED25519_SIGNER = "ED25519"
ML_KEM_768 = "ML-KEM-768"
ML_DSA_65 = "ML-DSA-65"
HYBRID_X25519_ML_KEM_768 = "X25519-ML-KEM-768-HKDF-SHA256"
HYBRID_ED25519_ML_DSA_65 = "ED25519-ML-DSA-65"


class Kem(Protocol):
    def generate_keypair(self) -> tuple[bytes, bytes]: ...

    def encapsulate(self, public_key: bytes) -> tuple[bytes, bytes]: ...

    def decapsulate(self, private_key: bytes, encapsulation: bytes) -> bytes: ...


class Signer(Protocol):
    def generate_keypair(self) -> tuple[bytes, bytes]: ...

    def sign(self, private_key: bytes, message: bytes) -> bytes: ...

    def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool: ...


class Aead(Protocol):
    def encrypt(
        self, key: bytes, plaintext: bytes, aad: bytes = b""
    ) -> tuple[bytes, bytes]: ...

    def decrypt(
        self, key: bytes, nonce: bytes, ciphertext: bytes, aad: bytes = b""
    ) -> bytes: ...


class Hash(Protocol):
    def digest(self, message: bytes) -> bytes: ...


class X25519HpkeKem:
    def __init__(self) -> None:
        self._kem = DHKEM_X25519()

    def generate_keypair(self) -> tuple[bytes, bytes]:
        private_key, public_key = self._kem.generate_key_pair()
        return (
            self._kem.serialize_private_key(private_key),
            self._kem.serialize_public_key(public_key),
        )

    def encapsulate(self, public_key: bytes) -> tuple[bytes, bytes]:
        recipient_key = self._kem.deserialize_public_key(public_key)
        shared_secret, encapsulation = self._kem.encap(recipient_key)
        return encapsulation, shared_secret

    def decapsulate(self, private_key: bytes, encapsulation: bytes) -> bytes:
        recipient_key = self._kem.deserialize_private_key(private_key)
        return self._kem.decap(encapsulation, recipient_key)


class Ed25519Signer:
    def generate_keypair(self) -> tuple[bytes, bytes]:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        private_key = Ed25519PrivateKey.generate()
        return (
            private_key.private_bytes_raw(),
            private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw),
        )

    def sign(self, private_key: bytes, message: bytes) -> bytes:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        return Ed25519PrivateKey.from_private_bytes(private_key).sign(message)

    def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        try:
            Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
        except (InvalidSignature, ValueError):
            return False
        return True


@dataclass(frozen=True)
class Aes256Gcm:
    def encrypt(
        self, key: bytes, plaintext: bytes, aad: bytes = b""
    ) -> tuple[bytes, bytes]:
        from os import urandom

        nonce = urandom(12)
        return nonce, AESGCM(key).encrypt(nonce, plaintext, aad)

    def decrypt(
        self, key: bytes, nonce: bytes, ciphertext: bytes, aad: bytes = b""
    ) -> bytes:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)


@dataclass(frozen=True)
class ChaCha20Poly1305Aead:
    def encrypt(
        self, key: bytes, plaintext: bytes, aad: bytes = b""
    ) -> tuple[bytes, bytes]:
        from os import urandom

        nonce = urandom(12)
        return nonce, ChaCha20Poly1305(key).encrypt(nonce, plaintext, aad)

    def decrypt(
        self, key: bytes, nonce: bytes, ciphertext: bytes, aad: bytes = b""
    ) -> bytes:
        return ChaCha20Poly1305(key).decrypt(nonce, ciphertext, aad)


@dataclass(frozen=True)
class Sha256:
    def digest(self, message: bytes) -> bytes:
        return hashlib.sha256(message).digest()


KEM_REGISTRY: dict[str, Kem] = {HPKE_X25519_KEM: X25519HpkeKem()}
SIGNER_REGISTRY: dict[str, Signer] = {ED25519_SIGNER: Ed25519Signer()}
AEAD_REGISTRY: dict[str, Aead] = {
    AES_256_GCM: Aes256Gcm(),
    CHACHA20_POLY1305: ChaCha20Poly1305Aead(),
}
HASH_REGISTRY: dict[str, Hash] = {SHA_256: Sha256()}


def register_kem(alg: str, implementation: Kem, *, replace: bool = False) -> None:
    _register(KEM_REGISTRY, alg, implementation, replace)


def register_signer(alg: str, implementation: Signer, *, replace: bool = False) -> None:
    _register(SIGNER_REGISTRY, alg, implementation, replace)


def register_aead(alg: str, implementation: Aead, *, replace: bool = False) -> None:
    _register(AEAD_REGISTRY, alg, implementation, replace)


def register_hash(alg: str, implementation: Hash, *, replace: bool = False) -> None:
    _register(HASH_REGISTRY, alg, implementation, replace)


def _register(registry: dict, alg: str, implementation: object, replace: bool) -> None:
    if not isinstance(alg, str) or not alg or len(alg) > 112:
        raise ValueError("Algorithm identifiers must contain 1-112 characters.")
    if alg in registry and not replace:
        raise ValueError(f"Algorithm {alg!r} is already registered.")
    registry[alg] = implementation


def _pack_parts(*parts: bytes) -> bytes:
    return b"".join(struct.pack(">I", len(part)) + part for part in parts)


def _unpack_parts(value: bytes, count: int) -> tuple[bytes, ...]:
    parts = []
    offset = 0
    for _ in range(count):
        if len(value) < offset + 4:
            raise ValueError("Malformed hybrid encoding.")
        length = struct.unpack_from(">I", value, offset)[0]
        offset += 4
        if len(value) < offset + length:
            raise ValueError("Malformed hybrid encoding.")
        parts.append(value[offset : offset + length])
        offset += length
    if offset != len(value):
        raise ValueError("Malformed hybrid encoding.")
    return tuple(parts)


def _combine_hybrid_secrets(alg: str, classical: bytes, post_quantum: bytes) -> bytes:
    framed = _pack_parts(classical, post_quantum)
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"KIBICHI-HYBRID-KEM-V1\x00" + alg.encode("ascii"),
    ).derive(framed)


class HybridX25519MlKem768:
    def __init__(self, oqs_module) -> None:
        self._oqs = oqs_module
        self._classical = DHKEM_X25519()

    def generate_keypair(self) -> tuple[bytes, bytes]:
        private_key, public_key = self._classical.generate_key_pair()
        with self._oqs.KeyEncapsulation(ML_KEM_768) as kem:
            pq_public_key = kem.generate_keypair()
            pq_private_key = kem.export_secret_key()
        return (
            _pack_parts(
                self._classical.serialize_private_key(private_key), pq_private_key
            ),
            _pack_parts(
                self._classical.serialize_public_key(public_key), pq_public_key
            ),
        )

    def encapsulate(self, public_key: bytes) -> tuple[bytes, bytes]:
        classical_public_key, pq_public_key = _unpack_parts(public_key, 2)
        recipient_key = self._classical.deserialize_public_key(classical_public_key)
        classical_secret, classical_encapsulation = self._classical.encap(recipient_key)
        with self._oqs.KeyEncapsulation(ML_KEM_768) as kem:
            pq_encapsulation, pq_secret = kem.encap_secret(pq_public_key)
        return (
            _pack_parts(classical_encapsulation, pq_encapsulation),
            _combine_hybrid_secrets(
                HYBRID_X25519_ML_KEM_768,
                classical_secret,
                pq_secret,
            ),
        )

    def decapsulate(self, private_key: bytes, encapsulation: bytes) -> bytes:
        classical_private_key, pq_private_key = _unpack_parts(private_key, 2)
        classical_encapsulation, pq_encapsulation = _unpack_parts(encapsulation, 2)
        recipient_key = self._classical.deserialize_private_key(classical_private_key)
        classical_secret = self._classical.decap(classical_encapsulation, recipient_key)
        with self._oqs.KeyEncapsulation(ML_KEM_768, pq_private_key) as kem:
            pq_secret = kem.decap_secret(pq_encapsulation)
        return _combine_hybrid_secrets(
            HYBRID_X25519_ML_KEM_768,
            classical_secret,
            pq_secret,
        )


class HybridEd25519MlDsa65:
    def __init__(self, oqs_module) -> None:
        self._oqs = oqs_module
        self._classical = Ed25519Signer()

    def generate_keypair(self) -> tuple[bytes, bytes]:
        classical_private_key, classical_public_key = self._classical.generate_keypair()
        with self._oqs.Signature(ML_DSA_65) as signer:
            pq_public_key = signer.generate_keypair()
            pq_private_key = signer.export_secret_key()
        return (
            _pack_parts(classical_private_key, pq_private_key),
            _pack_parts(classical_public_key, pq_public_key),
        )

    def sign(self, private_key: bytes, message: bytes) -> bytes:
        classical_private_key, pq_private_key = _unpack_parts(private_key, 2)
        transcript = b"KIBICHI-HYBRID-SIGNATURE-V1\x00" + message
        classical_signature = self._classical.sign(classical_private_key, transcript)
        with self._oqs.Signature(ML_DSA_65, pq_private_key) as signer:
            pq_signature = signer.sign(transcript)
        return _pack_parts(classical_signature, pq_signature)

    def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool:
        try:
            classical_public_key, pq_public_key = _unpack_parts(public_key, 2)
            classical_signature, pq_signature = _unpack_parts(signature, 2)
        except ValueError:
            return False
        transcript = b"KIBICHI-HYBRID-SIGNATURE-V1\x00" + message
        if not self._classical.verify(
            classical_public_key, transcript, classical_signature
        ):
            return False
        with self._oqs.Signature(ML_DSA_65) as verifier:
            return verifier.verify(transcript, pq_signature, pq_public_key)


def enable_hybrid_algorithms() -> None:
    try:
        import oqs
    except ImportError as error:
        raise RuntimeError(
            "Hybrid crypto is enabled but liboqs-python is not installed; "
            "install kibichi-crypto[hybrid]."
        ) from error
    available_kems = oqs.get_enabled_kem_mechanisms()
    available_signatures = oqs.get_enabled_sig_mechanisms()
    if ML_KEM_768 not in available_kems or ML_DSA_65 not in available_signatures:
        raise RuntimeError(
            "The installed liboqs build does not enable ML-KEM-768 and ML-DSA-65."
        )
    register_kem(
        ML_KEM_768,
        _OqsMlKem768(oqs),
        replace=ML_KEM_768 in KEM_REGISTRY,
    )
    register_signer(
        ML_DSA_65,
        _OqsMlDsa65(oqs),
        replace=ML_DSA_65 in SIGNER_REGISTRY,
    )
    register_kem(
        HYBRID_X25519_ML_KEM_768,
        HybridX25519MlKem768(oqs),
        replace=HYBRID_X25519_ML_KEM_768 in KEM_REGISTRY,
    )
    register_signer(
        HYBRID_ED25519_ML_DSA_65,
        HybridEd25519MlDsa65(oqs),
        replace=HYBRID_ED25519_ML_DSA_65 in SIGNER_REGISTRY,
    )


class _OqsMlKem768:
    def __init__(self, oqs_module) -> None:
        self._oqs = oqs_module

    def generate_keypair(self) -> tuple[bytes, bytes]:
        with self._oqs.KeyEncapsulation(ML_KEM_768) as kem:
            public_key = kem.generate_keypair()
            return kem.export_secret_key(), public_key

    def encapsulate(self, public_key: bytes) -> tuple[bytes, bytes]:
        with self._oqs.KeyEncapsulation(ML_KEM_768) as kem:
            ciphertext, shared_secret = kem.encap_secret(public_key)
        return ciphertext, shared_secret

    def decapsulate(self, private_key: bytes, encapsulation: bytes) -> bytes:
        with self._oqs.KeyEncapsulation(ML_KEM_768, private_key) as kem:
            return kem.decap_secret(encapsulation)


class _OqsMlDsa65:
    def __init__(self, oqs_module) -> None:
        self._oqs = oqs_module

    def generate_keypair(self) -> tuple[bytes, bytes]:
        with self._oqs.Signature(ML_DSA_65) as signer:
            public_key = signer.generate_keypair()
            return signer.export_secret_key(), public_key

    def sign(self, private_key: bytes, message: bytes) -> bytes:
        with self._oqs.Signature(ML_DSA_65, private_key) as signer:
            return signer.sign(message)

    def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool:
        with self._oqs.Signature(ML_DSA_65) as verifier:
            return verifier.verify(message, signature, public_key)


__all__ = [
    "AEAD_REGISTRY",
    "AES_256_GCM",
    "CHACHA20_POLY1305",
    "ED25519_SIGNER",
    "HASH_REGISTRY",
    "HPKE_X25519_KEM",
    "HYBRID_ED25519_ML_DSA_65",
    "HYBRID_X25519_ML_KEM_768",
    "KEM_REGISTRY",
    "ML_DSA_65",
    "ML_KEM_768",
    "SHA_256",
    "SIGNER_REGISTRY",
    "Aead",
    "Hash",
    "Kem",
    "Signer",
    "enable_hybrid_algorithms",
    "register_aead",
    "register_hash",
    "register_kem",
    "register_signer",
]
