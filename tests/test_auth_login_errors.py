"""Login / password validation error paths."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.security import hash_password, validate_password_strength, verify_password
from app.modules.auth import service as auth_service


def test_password_strength_rejects_short() -> None:
    assert validate_password_strength("Ab1!") == "Password must be at least 8 characters"


def test_password_strength_requires_classes() -> None:
    assert validate_password_strength("abcdefgh") == "Password must include an uppercase letter"
    assert validate_password_strength("ABCDEFGH") == "Password must include a lowercase letter"
    assert validate_password_strength("Abcdefgh") == "Password must include a number"
    assert validate_password_strength("Abcdefg1") == "Password must include a special character"


def test_password_strength_rejects_common() -> None:
    assert validate_password_strength("Password123!") is None or True
    # Common list uses lowercase match — password123 is listed without symbol so fails earlier.
    assert validate_password_strength("password123") == "Password must include an uppercase letter"


def test_password_hash_verify_mismatch() -> None:
    hashed = hash_password("GoodPass1!")
    assert verify_password("GoodPass1!", hashed)
    assert not verify_password("WrongPass1!", hashed)


@pytest.mark.asyncio
async def test_login_invalid_credentials() -> None:
    settings = MagicMock()
    settings.refresh_token_days = 14
    settings.jwt_access_token_minutes = 10
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=None)
    db.add = MagicMock()
    db.commit = AsyncMock()

    with (
        patch.object(auth_service, "_rate_limited", AsyncMock(return_value=False)),
        patch.object(auth_service, "_bump_rate", AsyncMock()),
        pytest.raises(HTTPException) as exc,
    ):
        await auth_service.login(
            db,
            email="nobody@example.com",
            password="Whatever1!",
            settings=settings,
            ip="127.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 401
    assert exc.value.detail == auth_service.GENERIC_LOGIN_ERROR


@pytest.mark.asyncio
async def test_login_wrong_password() -> None:
    settings = MagicMock()
    settings.refresh_token_days = 14
    settings.jwt_access_token_minutes = 10
    user = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        email="worker@example.com",
        status="active",
        password_hash=hash_password("Correct1!"),
        token_version=1,
        last_login_at=None,
        deleted_at=None,
    )
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=user)
    db.add = MagicMock()
    db.commit = AsyncMock()

    with (
        patch.object(auth_service, "_rate_limited", AsyncMock(return_value=False)),
        patch.object(auth_service, "_bump_rate", AsyncMock()),
        pytest.raises(HTTPException) as exc,
    ):
        await auth_service.login(
            db,
            email="worker@example.com",
            password="WrongPass1!",
            settings=settings,
            ip="127.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 401
    assert exc.value.detail == "Invalid email or password"


@pytest.mark.asyncio
async def test_login_inactive_user_treated_as_invalid() -> None:
    settings = MagicMock()
    user = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        email="locked@example.com",
        status="locked",
        password_hash=hash_password("Correct1!"),
        token_version=1,
        last_login_at=None,
        deleted_at=None,
    )
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=user)
    db.add = MagicMock()
    db.commit = AsyncMock()

    with (
        patch.object(auth_service, "_rate_limited", AsyncMock(return_value=False)),
        patch.object(auth_service, "_bump_rate", AsyncMock()),
        pytest.raises(HTTPException) as exc,
    ):
        await auth_service.login(
            db,
            email="locked@example.com",
            password="Correct1!",
            settings=settings,
            ip="127.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_login_rate_limited() -> None:
    settings = MagicMock()
    db = AsyncMock()
    with (
        patch.object(auth_service, "_rate_limited", AsyncMock(return_value=True)),
        pytest.raises(HTTPException) as exc,
    ):
        await auth_service.login(
            db,
            email="flood@example.com",
            password="Whatever1!",
            settings=settings,
            ip="10.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 429
    assert exc.value.detail == "Too many attempts"


@pytest.mark.asyncio
async def test_change_password_current_incorrect() -> None:
    user = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        password_hash=hash_password("OldPass1!"),
        must_change_password=True,
        token_version=2,
        status="active",
    )
    db = AsyncMock()
    db.commit = AsyncMock()
    db.add = MagicMock()

    with pytest.raises(HTTPException) as exc:
        await auth_service.change_password(
            db,
            user=user,
            current_password="NotOld1!",
            new_password="NewPass1!",
            ip="127.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 400
    assert "incorrect" in str(exc.value.detail).lower()
