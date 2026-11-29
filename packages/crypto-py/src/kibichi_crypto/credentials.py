from __future__ import annotations

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerifyMismatchError

_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


def hash_secret(secret: str) -> str:
    if not isinstance(secret, str) or not secret:
        raise ValueError("Secret must be a non-empty string.")
    return _PASSWORD_HASHER.hash(secret)


def verify_secret(encoded_hash: str, secret: str) -> bool:
    if not isinstance(encoded_hash, str) or not encoded_hash:
        raise ValueError("Encoded Argon2id hash must be a non-empty string.")
    if not isinstance(secret, str):
        raise ValueError("Secret must be a string.")
    try:
        return _PASSWORD_HASHER.verify(encoded_hash, secret)
    except VerifyMismatchError:
        return False


__all__ = ["hash_secret", "verify_secret"]
