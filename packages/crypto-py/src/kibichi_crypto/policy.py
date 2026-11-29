from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from . import (
    AES_256_GCM_ENVELOPE,
    HPKE_X25519_CHACHA20,
    HYBRID_HPKE_X25519_CHACHA20,
)
from .registry import (
    AEAD_REGISTRY,
    HASH_REGISTRY,
    KEM_REGISTRY,
    SIGNER_REGISTRY,
    enable_hybrid_algorithms,
)

_WEAK_ALGORITHMS = frozenset({"MD5", "SHA-1", "SHA1", "RSA", "3DES"})


class CryptoPolicyError(ValueError):
    pass


def load_crypto_policy(path: str | Path | None = None) -> dict[str, Any]:
    configured_path = path or os.environ.get("KIBICHI_CRYPTO_CONFIG")
    if configured_path is None:
        configured_path = Path(__file__).resolve().parents[4] / "config" / "crypto.yaml"
    try:
        with Path(configured_path).open(encoding="utf-8") as policy_file:
            policy = yaml.safe_load(policy_file)
    except OSError as error:
        raise CryptoPolicyError(
            f"Could not read crypto policy {configured_path}."
        ) from error
    if not isinstance(policy, dict):
        raise CryptoPolicyError("Crypto policy must be a YAML object.")
    return policy


def validate_crypto_policy(policy: dict[str, Any]) -> None:
    if policy.get("version") != 1:
        raise CryptoPolicyError("Unsupported crypto policy version.")
    features = policy.get("features")
    purposes = policy.get("purposes")
    if not isinstance(features, dict) or not isinstance(purposes, dict):
        raise CryptoPolicyError("Crypto policy must define features and purposes.")
    allow_rsa = features.get("rsa_compatibility") is True
    hybrid_kem_enabled = features.get("hybrid_kem") is True
    hybrid_signatures_enabled = features.get("hybrid_signatures") is True
    active_algorithms = []

    transport = purposes.get("transport_payloads")
    if not isinstance(transport, dict):
        raise CryptoPolicyError("transport_payloads policy is missing.")
    active_algorithms.extend(
        (transport.get("envelope_alg"), transport.get("kem"), transport.get("aead"))
    )
    data_at_rest = purposes.get("data_at_rest")
    if not isinstance(data_at_rest, dict):
        raise CryptoPolicyError("data_at_rest policy is missing.")
    active_algorithms.extend(
        (
            data_at_rest.get("envelope_alg"),
            data_at_rest.get("aead"),
            data_at_rest.get("key_wrap"),
        )
    )
    signatures = purposes.get("signatures")
    if not isinstance(signatures, dict) or not isinstance(
        signatures.get("active"), list
    ):
        raise CryptoPolicyError("signatures.active must be a list.")
    active_algorithms.extend(signatures["active"])
    hashing = purposes.get("hashing")
    if not isinstance(hashing, dict):
        raise CryptoPolicyError("hashing policy is missing.")
    active_algorithms.append(hashing.get("active"))
    credentials = purposes.get("credentials")
    if not isinstance(credentials, dict) or any(
        credentials.get(name) != "ARGON2ID" for name in ("passwords", "api_secrets")
    ):
        raise CryptoPolicyError(
            "Stored password and API-secret verifiers must use ARGON2ID."
        )

    available = KEM_REGISTRY | AEAD_REGISTRY | SIGNER_REGISTRY | HASH_REGISTRY
    for alg in active_algorithms:
        if not isinstance(alg, str) or not alg:
            raise CryptoPolicyError(
                "Active algorithm identifiers must be non-empty strings."
            )
        if alg.upper() in _WEAK_ALGORITHMS or ("RSA" in alg.upper() and not allow_rsa):
            raise CryptoPolicyError(
                f"Weak or disabled algorithm {alg!r} is configured."
            )
        if alg.startswith("X25519-ML-KEM-") and not hybrid_kem_enabled:
            raise CryptoPolicyError(f"Hybrid KEM algorithm {alg!r} is disabled.")
        if alg == HYBRID_HPKE_X25519_CHACHA20 and not hybrid_kem_enabled:
            raise CryptoPolicyError(f"Hybrid KEM algorithm {alg!r} is disabled.")
        if alg.startswith("ED25519-ML-DSA-") and not hybrid_signatures_enabled:
            raise CryptoPolicyError(f"Hybrid signature algorithm {alg!r} is disabled.")
        if alg not in available and alg not in {
            HPKE_X25519_CHACHA20,
            HYBRID_HPKE_X25519_CHACHA20,
            AES_256_GCM_ENVELOPE,
            "AES-256-GCM-ENVELOPE-v1",
            "AES-256-GCM-KEY-WRAP",
        }:
            raise CryptoPolicyError(f"Algorithm {alg!r} is not registered.")
    if hybrid_kem_enabled:
        from .registry import HYBRID_X25519_ML_KEM_768

        if HYBRID_X25519_ML_KEM_768 not in KEM_REGISTRY:
            raise CryptoPolicyError("Hybrid KEM is enabled but not registered.")
    if hybrid_signatures_enabled:
        from .registry import HYBRID_ED25519_ML_DSA_65

        if HYBRID_ED25519_ML_DSA_65 not in SIGNER_REGISTRY:
            raise CryptoPolicyError("Hybrid signatures are enabled but not registered.")

    for purpose_name, purpose in purposes.items():
        if not isinstance(purpose, dict):
            raise CryptoPolicyError(f"Purpose {purpose_name!r} must be an object.")
        sunset = purpose.get("sunset_date")
        if sunset is not None:
            try:
                date.fromisoformat(sunset)
            except (TypeError, ValueError) as error:
                raise CryptoPolicyError(
                    f"Purpose {purpose_name!r} has an invalid sunset_date."
                ) from error
        legacy = purpose.get("accepted_legacy", [])
        if not isinstance(legacy, list) or not all(
            isinstance(item, str) for item in legacy
        ):
            raise CryptoPolicyError(
                f"Purpose {purpose_name!r} accepted_legacy must be a list."
            )


def initialize_crypto_policy(path: str | Path | None = None) -> dict[str, Any]:
    policy = load_crypto_policy(path)
    features = policy.get("features", {})
    if isinstance(features, dict) and (
        features.get("hybrid_kem") is True or features.get("hybrid_signatures") is True
    ):
        enable_hybrid_algorithms()
    validate_crypto_policy(policy)
    return policy


__all__ = [
    "CryptoPolicyError",
    "initialize_crypto_policy",
    "load_crypto_policy",
    "validate_crypto_policy",
]
