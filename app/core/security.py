"""Password hashing (Argon2id) and JWT helpers — secrets from Settings only."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from jose import JWTError, jwt

from app.core.config import get_settings

_ph = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)


COMMON_PASSWORDS = frozenset(
    {
        "password",
        "password123",
        "1234567890",
        "qwerty1234",
        "admin12345",
        "changeme123",
        "welcome123",
        "letmein1234",
    }
)


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def validate_password_strength(password: str) -> str | None:
    """Min 8 chars; must include upper, lower, digit, and a symbol."""
    if len(password) < 8:
        return "Password must be at least 8 characters"
    if not any(c.isupper() for c in password):
        return "Password must include an uppercase letter"
    if not any(c.islower() for c in password):
        return "Password must include a lowercase letter"
    if not any(c.isdigit() for c in password):
        return "Password must include a number"
    if not any(not c.isalnum() for c in password):
        return "Password must include a special character"
    if password.lower() in COMMON_PASSWORDS:
        return "Password is too common"
    return None


def create_access_token(
    *,
    user_id: UUID,
    organization_id: UUID,
    session_id: UUID,
    token_version: int,
) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "org": str(organization_id),
        "sid": str(session_id),
        "tv": token_version,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_access_token_minutes),
        "type": "access",
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any] | None:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        if payload.get("type") != "access":
            return None
        return payload
    except JWTError:
        return None


def new_refresh_token() -> tuple[str, str]:
    """Return (raw_token, sha256_hex_hash)."""
    raw = secrets.token_urlsafe(32)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return raw, digest


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
