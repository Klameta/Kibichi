from functools import lru_cache
import os

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .realtime import ACCESS_TOKEN_TTL_SECONDS, AccessTokenError, issue_access_token

router = APIRouter()

_DEMO_ROLES = {"admin": "admin", "user": "operator"}


class DemoLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


@lru_cache(maxsize=4)
def _password_hashes(admin_password: str, user_password: str) -> dict[str, str]:
    hasher = PasswordHasher()
    return {
        "admin": hasher.hash(admin_password),
        "user": hasher.hash(user_password),
    }


@router.post("/v1/auth/demo/login")
def login_demo_user(payload: DemoLoginRequest):
    if os.environ.get("DEMO_AUTH_ENABLED", "").lower() != "true":
        raise HTTPException(status_code=404, detail="Demo sign-in is disabled.")

    admin_password = os.environ.get("DEMO_ADMIN_PASSWORD", "")
    user_password = os.environ.get("DEMO_USER_PASSWORD", "")
    if not admin_password or not user_password:
        raise HTTPException(
            status_code=503,
            detail="Demo sign-in is enabled but its credentials are not configured.",
        )

    username = payload.username.strip()
    password_hashes = _password_hashes(admin_password, user_password)
    expected_hash = password_hashes.get(username, password_hashes["admin"])
    try:
        password_matches = PasswordHasher().verify(expected_hash, payload.password)
    except VerificationError:
        password_matches = False

    role = _DEMO_ROLES.get(username)
    if role is None or not password_matches:
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    try:
        access_token = issue_access_token(username, role)
    except AccessTokenError as error:
        raise HTTPException(
            status_code=503,
            detail="Console token signing is not configured.",
        ) from error

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_TTL_SECONDS,
        "role": role,
    }
