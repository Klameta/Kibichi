# Threat model: network/database readers; not compromised runtimes or key stores.
from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from rfc9180 import AEADID, HPKE, KDFID, KEMID

from .registry import (
    AEAD_REGISTRY,
    CHACHA20_POLY1305,
    HASH_REGISTRY,
    HPKE_X25519_KEM,
    HYBRID_ED25519_ML_DSA_65,
    HYBRID_X25519_ML_KEM_768,
    KEM_REGISTRY,
    ML_DSA_65,
    ML_KEM_768,
    SHA_256,
    SIGNER_REGISTRY,
    Aead,
    Hash,
    Kem,
    Signer,
    enable_hybrid_algorithms,
    register_aead,
    register_hash,
    register_kem,
    register_signer,
)

ENVELOPE_VERSION = 2
LEGACY_ENVELOPE_VERSION = 1
HPKE_X25519_CHACHA20 = "HPKE-X25519-HKDF-SHA256-CHACHA20POLY1305"
AES_256_GCM_ENVELOPE = "AES-256-GCM-ENVELOPE"
ED25519 = "ED25519"
HYBRID_HPKE_X25519_CHACHA20 = "HPKE-X25519-ML-KEM-768-HKDF-SHA256-CHACHA20POLY1305"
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
    seal_v2: (
        Callable[
            [str, bytes, bytes, bytes],
            tuple[bytes, bytes, dict[str, str | int] | None],
        ]
        | None
    ) = None
    open_v2: (
        Callable[
            [str, bytes, bytes, bytes, Mapping[str, object] | None, bytes],
            bytes,
        ]
        | None
    ) = None
    sign_v2: Callable[[str, bytes, bytes], tuple[bytes, bytes]] | None = None
    verify_v2: Callable[[str, bytes, bytes, bytes], bool] | None = None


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


def _header_v2(alg: str, kid: str) -> bytes:
    return json.dumps(
        {"alg": alg, "kid": kid, "v": ENVELOPE_VERSION},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _aad(alg: str, kid: str, purpose: str, external_aad: bytes) -> bytes:
    return (
        b"KIBICHI-CRYPTO-V1\x00"
        + purpose.encode("ascii")
        + b"\x00"
        + _header(alg, kid)
        + b"\x00"
        + external_aad
    )


def _aad_v2(alg: str, kid: str, purpose: str, external_aad: bytes) -> bytes:
    return (
        b"KIBICHI-CRYPTO-V2\x00"
        + purpose.encode("ascii")
        + b"\x00"
        + _header_v2(alg, kid)
        + b"\x00"
        + external_aad
    )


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


def _hpke_seal(
    kid: str, public_key: bytes, plaintext: bytes, aad: bytes
) -> tuple[bytes, bytes]:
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


def _hpke_seal_v2(
    kid: str,
    public_key: bytes,
    plaintext: bytes,
    aad: bytes,
) -> tuple[bytes, bytes, None]:
    encapsulated_key, ciphertext = _hpke().seal_base(
        public_key,
        b"KIBICHI-HPKE-V2\x00" + kid.encode("ascii"),
        _aad_v2(HPKE_X25519_CHACHA20, kid, "payload", aad),
        plaintext,
    )
    return b"", encapsulated_key + ciphertext, None


def _hpke_open_v2(
    kid: str,
    private_key: bytes,
    nonce: bytes,
    ciphertext: bytes,
    wrapped_key: Mapping[str, object] | None,
    aad: bytes,
) -> bytes:
    if wrapped_key is not None:
        raise ValueError("HPKE envelopes cannot contain a wrapped_key field.")
    if nonce or len(ciphertext) < _HPKE_ENCAPSULATED_KEY_BYTES + _AES_TAG_BYTES:
        raise ValueError("Malformed HPKE envelope.")
    encapsulated_key = ciphertext[:_HPKE_ENCAPSULATED_KEY_BYTES]
    return _hpke().open_base(
        encapsulated_key,
        private_key,
        b"KIBICHI-HPKE-V2\x00" + kid.encode("ascii"),
        _aad_v2(HPKE_X25519_CHACHA20, kid, "payload", aad),
        ciphertext[_HPKE_ENCAPSULATED_KEY_BYTES:],
    )


def _aes_seal(
    kid: str, master_key: bytes, plaintext: bytes, aad: bytes
) -> tuple[bytes, bytes]:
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


def _aes_seal_v2(
    kid: str,
    master_key: bytes,
    plaintext: bytes,
    aad: bytes,
) -> tuple[bytes, bytes, dict[str, str | int]]:
    if len(master_key) != 32:
        raise ValueError("AES-256-GCM master keys must be exactly 32 bytes.")
    data_key = os.urandom(32)
    data_nonce = os.urandom(_AES_NONCE_BYTES)
    wrap_nonce = os.urandom(_AES_NONCE_BYTES)
    wrapped_key = AESGCM(master_key).encrypt(
        wrap_nonce,
        data_key,
        _aad_v2(AES_256_GCM_ENVELOPE, kid, "wrap", aad),
    )
    encrypted = AESGCM(data_key).encrypt(
        data_nonce,
        plaintext,
        _aad_v2(AES_256_GCM_ENVELOPE, kid, "data", aad),
    )
    return (
        data_nonce,
        encrypted,
        {
            "v": ENVELOPE_VERSION,
            "alg": "AES-256-GCM-KEY-WRAP",
            "kid": kid,
            "nonce": _b64url_encode(wrap_nonce),
            "ct": _b64url_encode(wrapped_key),
        },
    )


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


def _aes_open_v2(
    kid: str,
    master_key: bytes,
    nonce: bytes,
    ciphertext: bytes,
    wrapped_key: Mapping[str, object] | None,
    aad: bytes,
) -> bytes:
    if wrapped_key is None:
        raise ValueError("AES-256-GCM v2 envelope is missing wrapped_key metadata.")
    wrapped_fields = set(wrapped_key)
    if wrapped_fields not in (
        {"v", "alg", "kid", "nonce", "ct"},
        {"v", "alg", "kid", "nonce", "ct", "payload_v"},
    ):
        raise ValueError("Wrapped-key fields do not match their version.")
    if (
        "payload_v" in wrapped_key
        and wrapped_key.get("payload_v") != LEGACY_ENVELOPE_VERSION
    ):
        raise ValueError("Unsupported payload encryption version.")
    if (
        type(wrapped_key.get("v")) is not int
        or wrapped_key.get("v") != ENVELOPE_VERSION
    ):
        raise ValueError("Unsupported wrapped-key version.")
    if wrapped_key.get("alg") != "AES-256-GCM-KEY-WRAP":
        raise ValueError("Unsupported wrapped-key algorithm.")
    wrapping_kid = wrapped_key.get("kid")
    if not isinstance(wrapping_kid, str):
        raise ValueError("Wrapped-key kid must be a string.")
    _validate_kid(wrapping_kid)
    if len(master_key) != 32 or len(nonce) != _AES_NONCE_BYTES:
        raise ValueError("Malformed AES-256-GCM envelope or master key.")
    wrap_nonce = _b64url_decode(wrapped_key.get("nonce"))
    encrypted_data_key = _b64url_decode(wrapped_key.get("ct"))
    if len(wrap_nonce) != _AES_NONCE_BYTES or len(encrypted_data_key) < _AES_TAG_BYTES:
        raise ValueError("Malformed wrapped key.")
    data_key = AESGCM(master_key).decrypt(
        wrap_nonce,
        encrypted_data_key,
        _aad_v2(AES_256_GCM_ENVELOPE, wrapping_kid, "wrap", aad),
    )
    if len(data_key) != 32:
        raise ValueError("Unwrapped record data key has an invalid size.")
    payload_version = wrapped_key.get("payload_v", ENVELOPE_VERSION)
    if type(payload_version) is not int or payload_version not in {
        LEGACY_ENVELOPE_VERSION,
        ENVELOPE_VERSION,
    }:
        raise ValueError("Unsupported payload encryption version.")
    data_aad = (
        _aad(AES_256_GCM_ENVELOPE, kid, "data", aad)
        if payload_version == LEGACY_ENVELOPE_VERSION
        else _aad_v2(AES_256_GCM_ENVELOPE, kid, "data", aad)
    )
    return AESGCM(data_key).decrypt(
        nonce,
        ciphertext,
        data_aad,
    )


def rewrap_data_key(
    envelope: Mapping[str, object],
    old_key: bytes,
    new_kid: str,
    new_key: bytes,
    *,
    aad: bytes = b"",
) -> dict[str, object]:
    version, alg, _, _, _, wrapped_key = _validate_envelope(envelope)
    if alg != AES_256_GCM_ENVELOPE:
        raise ValueError(
            "Only AES-256-GCM envelopes can be rewrapped without payload decryption."
        )
    if len(old_key) != 32 or len(new_key) != 32:
        raise ValueError("AES-256-GCM master keys must be exactly 32 bytes.")
    _validate_kid(new_kid)
    if version == LEGACY_ENVELOPE_VERSION:
        old_kid = envelope["kid"]
        ciphertext = _b64url_decode(envelope["ct"])
        if len(ciphertext) < _WRAP_PREFIX_BYTES + _AES_TAG_BYTES or ciphertext[0] != 1:
            raise ValueError("Malformed legacy AES-256-GCM envelope.")
        old_nonce = ciphertext[1 : 1 + _AES_NONCE_BYTES]
        old_ciphertext = ciphertext[1 + _AES_NONCE_BYTES : _WRAP_PREFIX_BYTES]
        encrypted_payload = ciphertext[_WRAP_PREFIX_BYTES:]
        data_key = AESGCM(old_key).decrypt(
            old_nonce,
            old_ciphertext,
            _aad(AES_256_GCM_ENVELOPE, old_kid, "wrap", aad),
        )
        if len(data_key) != 32:
            raise ValueError("Unwrapped record data key has an invalid size.")
        new_nonce = os.urandom(_AES_NONCE_BYTES)
        new_ciphertext = AESGCM(new_key).encrypt(
            new_nonce,
            data_key,
            _aad_v2(AES_256_GCM_ENVELOPE, new_kid, "wrap", aad),
        )
        updated = dict(envelope)
        updated.update(
            {
                "v": ENVELOPE_VERSION,
                "ct": _b64url_encode(encrypted_payload),
                "wrapped_key": {
                    "v": ENVELOPE_VERSION,
                    "alg": "AES-256-GCM-KEY-WRAP",
                    "kid": new_kid,
                    "nonce": _b64url_encode(new_nonce),
                    "ct": _b64url_encode(new_ciphertext),
                    "payload_v": LEGACY_ENVELOPE_VERSION,
                },
            }
        )
        return updated
    if wrapped_key is None:
        raise ValueError("AES-256-GCM v2 envelope is missing wrapped_key metadata.")
    old_kid = wrapped_key.get("kid")
    if not isinstance(old_kid, str):
        raise ValueError("Wrapped-key kid must be a string.")
    _validate_kid(old_kid)
    old_nonce = _b64url_decode(wrapped_key.get("nonce"))
    old_ciphertext = _b64url_decode(wrapped_key.get("ct"))
    if len(old_nonce) != _AES_NONCE_BYTES or len(old_ciphertext) < _AES_TAG_BYTES:
        raise ValueError("Malformed wrapped key.")
    data_key = AESGCM(old_key).decrypt(
        old_nonce,
        old_ciphertext,
        _aad_v2(AES_256_GCM_ENVELOPE, old_kid, "wrap", aad),
    )
    if len(data_key) != 32:
        raise ValueError("Unwrapped record data key has an invalid size.")
    new_nonce = os.urandom(_AES_NONCE_BYTES)
    new_ciphertext = AESGCM(new_key).encrypt(
        new_nonce,
        data_key,
        _aad_v2(AES_256_GCM_ENVELOPE, new_kid, "wrap", aad),
    )
    updated = dict(envelope)
    updated_wrapped_key = {
        "v": ENVELOPE_VERSION,
        "alg": "AES-256-GCM-KEY-WRAP",
        "kid": new_kid,
        "nonce": _b64url_encode(new_nonce),
        "ct": _b64url_encode(new_ciphertext),
    }
    if wrapped_key.get("payload_v") == LEGACY_ENVELOPE_VERSION:
        updated_wrapped_key["payload_v"] = LEGACY_ENVELOPE_VERSION
    updated["wrapped_key"] = updated_wrapped_key
    return updated


def _ed25519_sign(kid: str, private_key: bytes, message: bytes) -> tuple[bytes, bytes]:
    if len(private_key) != 32:
        raise ValueError("Ed25519 private keys must be 32-byte seeds.")
    signature = Ed25519PrivateKey.from_private_bytes(private_key).sign(
        b"KIBICHI-SIGNATURE-V1\x00" + _header(ED25519, kid) + b"\x00" + message
    )
    return b"", signature


def _ed25519_verify(
    kid: str, public_key: bytes, message: bytes, signature: bytes
) -> bool:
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


def _ed25519_sign_v2(
    kid: str, private_key: bytes, message: bytes
) -> tuple[bytes, bytes]:
    if len(private_key) != 32:
        raise ValueError("Ed25519 private keys must be 32-byte seeds.")
    signature = Ed25519PrivateKey.from_private_bytes(private_key).sign(
        b"KIBICHI-SIGNATURE-V2\x00" + _header_v2(ED25519, kid) + b"\x00" + message
    )
    return b"", signature


def _ed25519_verify_v2(
    kid: str,
    public_key: bytes,
    message: bytes,
    signature: bytes,
) -> bool:
    if len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            signature,
            b"KIBICHI-SIGNATURE-V2\x00" + _header_v2(ED25519, kid) + b"\x00" + message,
        )
    except InvalidSignature:
        return False
    return True


ALGORITHM_REGISTRY: dict[str, AlgorithmHandler] = {
    HPKE_X25519_CHACHA20: AlgorithmHandler(
        seal=_hpke_seal,
        open=_hpke_open,
        seal_v2=_hpke_seal_v2,
        open_v2=_hpke_open_v2,
    ),
    AES_256_GCM_ENVELOPE: AlgorithmHandler(
        seal=_aes_seal,
        open=_aes_open,
        seal_v2=_aes_seal_v2,
        open_v2=_aes_open_v2,
    ),
    ED25519: AlgorithmHandler(
        sign=_ed25519_sign,
        verify=_ed25519_verify,
        sign_v2=_ed25519_sign_v2,
        verify_v2=_ed25519_verify_v2,
    ),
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
) -> dict[str, object]:
    _validate_kid(kid)
    if alg == HYBRID_HPKE_X25519_CHACHA20:
        kem = KEM_REGISTRY.get(HYBRID_X25519_ML_KEM_768)
        aead = AEAD_REGISTRY.get(CHACHA20_POLY1305)
        if kem is None or aead is None:
            raise ValueError(f"Algorithm {alg!r} is disabled or unavailable.")
        encapsulation, shared_secret = kem.encapsulate(key)
        nonce, encrypted = aead.encrypt(
            shared_secret,
            plaintext,
            _aad_v2(alg, kid, "payload", aad),
        )
        return {
            "v": ENVELOPE_VERSION,
            "alg": alg,
            "kid": kid,
            "nonce": _b64url_encode(nonce),
            "ct": _b64url_encode(
                len(encapsulation).to_bytes(4, "big") + encapsulation + encrypted
            ),
        }
    handler = ALGORITHM_REGISTRY.get(alg)
    if handler is None or handler.seal_v2 is None:
        raise ValueError(f"Algorithm {alg!r} cannot encrypt.")
    nonce, ciphertext, wrapped_key = handler.seal_v2(kid, key, plaintext, aad)
    envelope: dict[str, str | int | dict[str, str | int]] = {
        "v": ENVELOPE_VERSION,
        "alg": alg,
        "kid": kid,
        "nonce": _b64url_encode(nonce),
        "ct": _b64url_encode(ciphertext),
    }
    if wrapped_key is not None:
        envelope["wrapped_key"] = wrapped_key
    return envelope


def _validate_envelope(
    envelope: Mapping[str, object],
) -> tuple[int, str, str, bytes, bytes, Mapping[str, object] | None]:
    if not isinstance(envelope, Mapping):
        raise ValueError("Envelope must be an object.")
    version = envelope.get("v")
    expected_fields = ENVELOPE_FIELDS
    if type(version) is int and version == ENVELOPE_VERSION:
        if "wrapped_key" in envelope:
            expected_fields = ENVELOPE_FIELDS | {"wrapped_key"}
    elif type(version) is not int or version != LEGACY_ENVELOPE_VERSION:
        raise ValueError("Unsupported envelope version.")
    if set(envelope) != expected_fields:
        raise ValueError("Envelope fields do not match its version.")
    if type(version) is not int:
        raise ValueError("Unsupported envelope version.")
    alg = envelope["alg"]
    kid = envelope["kid"]
    if not isinstance(alg, str) or not isinstance(kid, str):
        raise ValueError("Envelope alg and kid must be strings.")
    _validate_kid(kid)
    wrapped_key = envelope.get("wrapped_key")
    if wrapped_key is not None and not isinstance(wrapped_key, Mapping):
        raise ValueError("wrapped_key must be an object.")
    if wrapped_key is not None:
        wrapped_fields = set(wrapped_key)
        if wrapped_fields not in (
            {"v", "alg", "kid", "nonce", "ct"},
            {"v", "alg", "kid", "nonce", "ct", "payload_v"},
        ):
            raise ValueError("Wrapped-key fields do not match their version.")
        if (
            type(wrapped_key.get("v")) is not int
            or wrapped_key.get("v") != ENVELOPE_VERSION
            or not isinstance(wrapped_key.get("alg"), str)
            or not isinstance(wrapped_key.get("kid"), str)
            or not isinstance(wrapped_key.get("nonce"), str)
            or not isinstance(wrapped_key.get("ct"), str)
        ):
            raise ValueError("Wrapped-key fields have invalid types or versions.")
        if "payload_v" in wrapped_key and (
            type(wrapped_key.get("payload_v")) is not int
            or wrapped_key.get("payload_v") != LEGACY_ENVELOPE_VERSION
        ):
            raise ValueError("Unsupported payload encryption version.")
        _validate_kid(wrapped_key["kid"])
    return (
        version,
        alg,
        kid,
        _b64url_decode(envelope["nonce"]),
        _b64url_decode(envelope["ct"]),
        wrapped_key,
    )


def open_envelope(
    envelope: Mapping[str, object],
    keys: Mapping[str, bytes],
    *,
    aad: bytes = b"",
) -> bytes:
    version, alg, kid, nonce, ciphertext, wrapped_key = _validate_envelope(envelope)
    if alg == HYBRID_HPKE_X25519_CHACHA20:
        if (
            version != ENVELOPE_VERSION
            or wrapped_key is not None
            or len(ciphertext) < 4
        ):
            raise ValueError("Malformed hybrid HPKE envelope.")
        kem = KEM_REGISTRY.get(HYBRID_X25519_ML_KEM_768)
        aead = AEAD_REGISTRY.get(CHACHA20_POLY1305)
        if kem is None or aead is None:
            raise ValueError(f"Algorithm {alg!r} is disabled or unavailable.")
        encapsulation_size = int.from_bytes(ciphertext[:4], "big")
        if encapsulation_size == 0 or len(ciphertext) < 4 + encapsulation_size + 16:
            raise ValueError("Malformed hybrid HPKE encapsulation.")
        key_id = kid
        try:
            private_key = keys[key_id]
        except KeyError as error:
            raise ValueError(
                f"No decryption key is registered for kid {key_id!r}."
            ) from error
        shared_secret = kem.decapsulate(
            private_key,
            ciphertext[4 : 4 + encapsulation_size],
        )
        return aead.decrypt(
            shared_secret,
            nonce,
            ciphertext[4 + encapsulation_size :],
            _aad_v2(alg, kid, "payload", aad),
        )
    handler = ALGORITHM_REGISTRY.get(alg)
    if handler is None or handler.open is None:
        raise ValueError(f"Algorithm {alg!r} cannot decrypt.")
    key_id = kid
    if version == ENVELOPE_VERSION and wrapped_key is not None:
        wrapped_key_id = wrapped_key.get("kid")
        if not isinstance(wrapped_key_id, str):
            raise ValueError("Wrapped-key kid must be a string.")
        key_id = wrapped_key_id
    try:
        key = keys[key_id]
    except KeyError as error:
        raise ValueError(
            f"No decryption key is registered for kid {key_id!r}."
        ) from error
    if version == LEGACY_ENVELOPE_VERSION:
        if handler.open is None:
            raise ValueError(f"Algorithm {alg!r} cannot decrypt legacy envelopes.")
        return handler.open(kid, key, nonce, ciphertext, aad)
    if handler.open_v2 is None:
        raise ValueError(f"Algorithm {alg!r} cannot decrypt v2 envelopes.")
    return handler.open_v2(kid, key, nonce, ciphertext, wrapped_key, aad)


def seal_for_purpose(
    purpose: str,
    kid: str,
    key: bytes,
    plaintext: bytes,
    *,
    aad: bytes = b"",
    policy: Mapping[str, object] | None = None,
) -> dict[str, str | int | dict[str, str | int]]:
    if policy is None:
        from .policy import load_crypto_policy

        policy = load_crypto_policy()
    purposes = policy.get("purposes")
    if not isinstance(purposes, Mapping):
        raise ValueError("Crypto policy does not define purposes.")
    purpose_policy = purposes.get(purpose)
    if not isinstance(purpose_policy, Mapping):
        raise ValueError(f"Crypto policy has no purpose {purpose!r}.")
    alg = purpose_policy.get("envelope_alg")
    if not isinstance(alg, str):
        raise ValueError(
            f"Crypto purpose {purpose!r} has no active envelope algorithm."
        )
    return seal(alg, kid, key, plaintext, aad=aad)


def sign(
    kid: str,
    private_key: bytes,
    message: bytes,
    *,
    alg: str = ED25519,
) -> dict[str, str | int]:
    _validate_kid(kid)
    handler = ALGORITHM_REGISTRY.get(alg)
    if handler is not None and handler.sign_v2 is not None:
        nonce, signature = handler.sign_v2(kid, private_key, message)
    else:
        from .registry import SIGNER_REGISTRY

        signer = SIGNER_REGISTRY.get(alg)
        if signer is None:
            raise ValueError(f"Algorithm {alg!r} cannot sign.")
        signed_message = (
            b"KIBICHI-SIGNATURE-V2\x00" + _header_v2(alg, kid) + b"\x00" + message
        )
        nonce, signature = b"", signer.sign(private_key, signed_message)
    return {
        "v": ENVELOPE_VERSION,
        "alg": alg,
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
        version, alg, kid, nonce, signature, wrapped_key = _validate_envelope(envelope)
        if nonce or wrapped_key is not None:
            return False
        handler = ALGORITHM_REGISTRY.get(alg)
        verifier = (
            (
                handler.verify
                if version == LEGACY_ENVELOPE_VERSION
                else handler.verify_v2
                if handler is not None
                else None
            )
            if handler is not None
            else None
        )
        if verifier is not None:
            return verifier(kid, public_keys[kid], message, signature)
        if version != ENVELOPE_VERSION:
            return False
        from .registry import SIGNER_REGISTRY

        signer = SIGNER_REGISTRY.get(alg)
        if signer is None:
            return False
        signed_message = (
            b"KIBICHI-SIGNATURE-V2\x00" + _header_v2(alg, kid) + b"\x00" + message
        )
        return signer.verify(public_keys[kid], signed_message, signature)
    except (KeyError, TypeError, ValueError):
        return False


__all__ = [
    "AEAD_REGISTRY",
    "AES_256_GCM_ENVELOPE",
    "ALGORITHM_REGISTRY",
    "CHACHA20_POLY1305",
    "ED25519",
    "ENVELOPE_VERSION",
    "HASH_REGISTRY",
    "HPKE_X25519_CHACHA20",
    "HPKE_X25519_KEM",
    "HYBRID_ED25519_ML_DSA_65",
    "HYBRID_HPKE_X25519_CHACHA20",
    "HYBRID_X25519_ML_KEM_768",
    "KEM_REGISTRY",
    "LEGACY_ENVELOPE_VERSION",
    "ML_DSA_65",
    "ML_KEM_768",
    "SHA_256",
    "SIGNER_REGISTRY",
    "Aead",
    "AlgorithmHandler",
    "Hash",
    "Kem",
    "Signer",
    "enable_hybrid_algorithms",
    "generate_hpke_keypair",
    "open_envelope",
    "register_aead",
    "register_algorithm",
    "register_hash",
    "register_kem",
    "register_signer",
    "rewrap_data_key",
    "seal",
    "seal_for_purpose",
    "sign",
    "verify",
]
