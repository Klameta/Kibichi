from __future__ import annotations

import base64
import binascii
import json
import os
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from kibichi_crypto import ED25519, sign


def _decode_key(value: Any, label: str) -> bytes:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a base64 string.")
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError(f"{label} is not valid base64.") from error


def signing_key_specs(
    legacy_key: Ed25519PrivateKey | None = None,
) -> list[dict[str, Any]]:
    if legacy_key is not None:
        private_key = legacy_key.private_bytes_raw()
        public_key = legacy_key.public_key().public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        )
        return [
            {
                "kid": "audit-legacy",
                "alg": ED25519,
                "private_key": private_key,
                "public_key": public_key,
            }
        ]
    configured = os.environ.get("AUDIT_SIGNING_KEYS_JSON")
    if configured:
        try:
            values = json.loads(configured)
        except json.JSONDecodeError as error:
            raise ValueError("AUDIT_SIGNING_KEYS_JSON is not valid JSON.") from error
        if not isinstance(values, dict) or not values:
            raise ValueError("AUDIT_SIGNING_KEYS_JSON must be a non-empty object.")
        specs = []
        for kid, value in values.items():
            if (
                not isinstance(kid, str)
                or not isinstance(value, dict)
                or not isinstance(value.get("alg"), str)
            ):
                raise ValueError("Each audit signing key needs a kid and algorithm.")
            private_key = _decode_key(
                value.get("private_key"), f"private_key for {kid}"
            )
            public_value = value.get("public_key")
            public_key = (
                _decode_key(public_value, f"public_key for {kid}")
                if public_value is not None
                else None
            )
            if value["alg"] == ED25519 and public_key is None:
                public_key = (
                    Ed25519PrivateKey.from_private_bytes(private_key)
                    .public_key()
                    .public_bytes(
                        serialization.Encoding.Raw,
                        serialization.PublicFormat.Raw,
                    )
                )
            if public_key is None:
                raise ValueError(
                    f"A public_key is required for non-Ed25519 signer {kid}."
                )
            specs.append(
                {
                    "kid": kid,
                    "alg": value["alg"],
                    "private_key": private_key,
                    "public_key": public_key,
                }
            )
        return specs

    configured_key = os.environ.get("AUDIT_SIGNING_KEY", "")
    if not configured_key:
        return []
    if configured_key.startswith("-----BEGIN"):
        key = serialization.load_pem_private_key(
            configured_key.encode("ascii"),
            password=None,
        )
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("AUDIT_SIGNING_KEY must be an Ed25519 private key.")
        legacy_key = key
    else:
        private_key = _decode_key(configured_key, "AUDIT_SIGNING_KEY")
        if len(private_key) != 32:
            raise ValueError("AUDIT_SIGNING_KEY must decode to 32 bytes.")
        legacy_key = Ed25519PrivateKey.from_private_bytes(private_key)
    private_key = legacy_key.private_bytes_raw()
    public_key = legacy_key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    return [
        {
            "kid": "audit-legacy",
            "alg": ED25519,
            "private_key": private_key,
            "public_key": public_key,
        }
    ]


def sign_envelopes(message: bytes, specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        sign(spec["kid"], spec["private_key"], message, alg=spec["alg"])
        for spec in specs
    ]


def verify_envelopes(
    envelopes: list[dict[str, Any]],
    public_keys: dict[str, bytes],
    message: bytes,
) -> int:
    from kibichi_crypto import verify

    verified = 0
    for envelope in envelopes:
        kid = envelope.get("kid")
        if kid not in public_keys:
            continue
        if not verify(envelope, {kid: public_keys[kid]}, message):
            raise ValueError(f"Audit signature verification failed for kid {kid!r}.")
        verified += 1
    return verified
