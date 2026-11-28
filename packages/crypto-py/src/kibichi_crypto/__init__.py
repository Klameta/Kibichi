# Threat model: protects against network and database readers, not compromised runtimes or key stores.
from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import os
import re
from typing import Callable, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
)
from rfc9180 import AEADID, KDFID, KEMID, HPKE

ENVELOPE_VERSION = 1
HPKE_X25519_CHACHA20 = "HPKE-X25519-HKDF-SHA256-CHACHA20POLY1305"
AES_256_GCM_ENVELOPE = "AES-256-GCM-ENVELOPE"
ED25519 = "ED25519"
ENVELOPE_FIELDS = frozenset({"v", "alg", "kid", "nonce", "ct"})
_HPKE_ENCAPSULATED_KEY_BYTES = 32
_AES_NONCE_BYTES = 12
_AES_TAG_BYTES = 16
_WRAPPED_KEY_BYTES = 32 + _AES_TAG_BYTES
_WRAP_PREFIX_BYTES = 1 + _AES_NONCE_BYTES + _WRAPPED_KEY_BYTES
_BASE64URL = re.compile(r"^[A-Za-z0-9_-]*$")
_KID = re.compile(r"^[A-Za-z0-9._-]{1,112}$")


@dataclass(frozen=True)
class AlgorithmHandler:
    seal: Callable[[str, bytes, bytes, bytes], tuple[bytes, bytes]] | None = None
    open: Callable[[str, bytes, bytes, bytes, bytes], bytes] | None = None
    sign: Callable[[str, bytes, bytes], tuple[bytes, bytes]] | None = None
    verify: Callable[[str, bytes, bytes, bytes], bool] | None = None


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not _BASE64URL.fullmatch(value):
        raise ValueError("Envelope binary fields must be unpadded base64url strings.")
    decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if _b64url_encode(decoded) != value:
        raise ValueError("Envelope binary field is not canonical base64url.")
    return decoded


def _validate_kid(kid: str) -> None:
    if not isinstance(kid, str) or not _KID.fullmatch(kid):
        raise ValueError("kid must be 1-112 ASCII letters, digits, '.', '_' or '-'.")


def _header(alg: str, kid: str) -> bytes:
    return json.dumps(
        {"alg": alg, "kid": kid, "v": ENVELOPE_VERSION},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _aad(alg: str, kid: str, purpose: str, external_aad: bytes) -> bytes:
    return b"KIBICHI-CRYPTO-V1\x00" + purpose.encode("ascii") + b"\x00" + _header(
        alg, kid
    ) + b"\x00" + external_aad


def _hpke() -> HPKE:
    return HPKE(
        KEMID.DHKEM_X25519_HKDF_SHA256,
        KDFID.HKDF_SHA256,
        AEADID.CHACHA20_POLY1305,
    )


def generate_hpke_keypair() -> tuple[bytes, bytes]:
    private_key = X25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return (
        private_key.private_bytes_raw(),
        public_key,
    )


def _hpke_seal(kid: str, public_key: bytes, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
    encapsulated_key, ciphertext = _hpke().seal_base(
        public_key,
        b"KIBICHI-HPKE-V1\x00" + kid.encode("ascii"),
        aad,
        plaintext,
    )
    return b"", encapsulated_key + ciphertext


def _hpke_open(
    kid: str,
    private_key: bytes,
    nonce: bytes,
    ciphertext: bytes,
    aad: bytes,
) -> bytes:
    if nonce or len(ciphertext) < _HPKE_ENCAPSULATED_KEY_BYTES + _AES_TAG_BYTES:
        raise ValueError("Malformed HPKE envelope.")
    encapsulated_key = ciphertext[:_HPKE_ENCAPSULATED_KEY_BYTES]
    return _hpke().open_base(
        encapsulated_key,
        private_key,
        b"KIBICHI-HPKE-V1\x00" + kid.encode("ascii"),
        aad,
        ciphertext[_HPKE_ENCAPSULATED_KEY_BYTES:],
    )


def _aes_seal(kid: str, master_key: bytes, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
    if len(master_key) != 32:
        raise ValueError("AES-256-GCM master keys must be exactly 32 bytes.")
    data_key = os.urandom(32)
    data_nonce = os.urandom(_AES_NONCE_BYTES)
    wrap_nonce = os.urandom(_AES_NONCE_BYTES)
    wrapped_key = AESGCM(master_key).encrypt(
        wrap_nonce,
        data_key,
        _aad(AES_256_GCM_ENVELOPE, kid, "wrap", aad),
    )
    encrypted = AESGCM(data_key).encrypt(
        data_nonce,
        plaintext,
        _aad(AES_256_GCM_ENVELOPE, kid, "data", aad),
    )
    return data_nonce, b"\x01" + wrap_nonce + wrapped_key + encrypted


def _aes_open(
    kid: str,
    master_key: bytes,
    nonce: bytes,
    ciphertext: bytes,
    aad: bytes,
) -> bytes:
    if len(master_key) != 32 or len(nonce) != _AES_NONCE_BYTES:
        raise ValueError("Malformed AES-256-GCM envelope or master key.")
    if len(ciphertext) < _WRAP_PREFIX_BYTES + _AES_TAG_BYTES or ciphertext[0] != 1:
        raise ValueError("Malformed AES-256-GCM envelope payload.")
    wrap_nonce = ciphertext[1 : 1 + _AES_NONCE_BYTES]
    wrapped_key = ciphertext[1 + _AES_NONCE_BYTES : _WRAP_PREFIX_BYTES]
    encrypted = ciphertext[_WRAP_PREFIX_BYTES:]
    data_key = AESGCM(master_key).decrypt(
        wrap_nonce,
        wrapped_key,
        _aad(AES_256_GCM_ENVELOPE, kid, "wrap", aad),
    )
    if len(data_key) != 32:
        raise ValueError("Unwrapped record data key has an invalid size.")
    return AESGCM(data_key).decrypt(
        nonce,
        encrypted,
        _aad(AES_256_GCM_ENVELOPE, kid, "data", aad),
    )


def _ed25519_sign(kid: str, private_key: bytes, message: bytes) -> tuple[bytes, bytes]:
    if len(private_key) != 32:
        raise ValueError("Ed25519 private keys must be 32-byte seeds.")
    signature = Ed25519PrivateKey.from_private_bytes(private_key).sign(
        b"KIBICHI-SIGNATURE-V1\x00" + _header(ED25519, kid) + b"\x00" + message
    )
    return b"", signature


def _ed25519_verify(kid: str, public_key: bytes, message: bytes, signature: bytes) -> bool:
    if len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            signature,
            b"KIBICHI-SIGNATURE-V1\x00" + _header(ED25519, kid) + b"\x00" + message,
        )
    except InvalidSignature:
        return False
    return True


ALGORITHM_REGISTRY: dict[str, AlgorithmHandler] = {
    HPKE_X25519_CHACHA20: AlgorithmHandler(seal=_hpke_seal, open=_hpke_open),
    AES_256_GCM_ENVELOPE: AlgorithmHandler(seal=_aes_seal, open=_aes_open),
    ED25519: AlgorithmHandler(sign=_ed25519_sign, verify=_ed25519_verify),
}


def register_algorithm(
    name: str,
    handler: AlgorithmHandler,
    *,
    replace: bool = False,
) -> None:
    _validate_kid(name)
    if name in ALGORITHM_REGISTRY and not replace:
        raise ValueError(f"Algorithm {name!r} is already registered.")
    ALGORITHM_REGISTRY[name] = handler


def seal(
    alg: str,
    kid: str,
    key: bytes,
    plaintext: bytes,
    *,
    aad: bytes = b"",
) -> dict[str, str | int]:
    _validate_kid(kid)
    handler = ALGORITHM_REGISTRY.get(alg)
    if handler is None or handler.seal is None:
        raise ValueError(f"Algorithm {alg!r} cannot encrypt.")
    nonce, ciphertext = handler.seal(kid, key, plaintext, aad)
    return {
        "v": ENVELOPE_VERSION,
        "alg": alg,
        "kid": kid,
        "nonce": _b64url_encode(nonce),
        "ct": _b64url_encode(ciphertext),
    }


def _validate_envelope(envelope: Mapping[str, object]) -> tuple[str, str, bytes, bytes]:
    if not isinstance(envelope, Mapping) or set(envelope) != ENVELOPE_FIELDS:
        raise ValueError("Envelope must contain exactly v, alg, kid, nonce and ct.")
    if type(envelope["v"]) is not int or envelope["v"] != ENVELOPE_VERSION:
        raise ValueError("Unsupported envelope version.")
    alg = envelope["alg"]
    kid = envelope["kid"]
    if not isinstance(alg, str) or not isinstance(kid, str):
        raise ValueError("Envelope alg and kid must be strings.")
    _validate_kid(kid)
    return alg, kid, _b64url_decode(envelope["nonce"]), _b64url_decode(envelope["ct"])


def open_envelope(
    envelope: Mapping[str, object],
    keys: Mapping[str, bytes],
    *,
    aad: bytes = b"",
) -> bytes:
    alg, kid, nonce, ciphertext = _validate_envelope(envelope)
    handler = ALGORITHM_REGISTRY.get(alg)
    if handler is None or handler.open is None:
        raise ValueError(f"Algorithm {alg!r} cannot decrypt.")
    try:
        key = keys[kid]
    except KeyError as error:
        raise ValueError(f"No decryption key is registered for kid {kid!r}.") from error
    return handler.open(kid, key, nonce, ciphertext, aad)


def sign(kid: str, private_key: bytes, message: bytes) -> dict[str, str | int]:
    _validate_kid(kid)
    handler = ALGORITHM_REGISTRY[ED25519]
    if handler.sign is None:
        raise ValueError("ED25519 signing is unavailable.")
    nonce, signature = handler.sign(kid, private_key, message)
    return {
        "v": ENVELOPE_VERSION,
        "alg": ED25519,
        "kid": kid,
        "nonce": _b64url_encode(nonce),
        "ct": _b64url_encode(signature),
    }


def verify(
    envelope: Mapping[str, object],
    public_keys: Mapping[str, bytes],
    message: bytes,
) -> bool:
    try:
        alg, kid, nonce, signature = _validate_envelope(envelope)
        if alg != ED25519 or nonce:
            return False
        handler = ALGORITHM_REGISTRY[ED25519]
        if handler.verify is None:
            return False
        return handler.verify(kid, public_keys[kid], message, signature)
    except (KeyError, TypeError, ValueError):
        return False


__all__ = [
    "AES_256_GCM_ENVELOPE",
    "ALGORITHM_REGISTRY",
    "ED25519",
    "HPKE_X25519_CHACHA20",
    "AlgorithmHandler",
    "ENVELOPE_VERSION",
    "generate_hpke_keypair",
    "open_envelope",
    "register_algorithm",
    "seal",
    "sign",
    "verify",
]
