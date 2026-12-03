"""Refresh / session token error paths."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.security import hash_token, new_refresh_token
from app.modules.auth import service as auth_service


def _settings() -> MagicMock:
    s = MagicMock()
    s.refresh_token_days = 14
    s.jwt_access_token_minutes = 10
    s.jwt_secret = "unit-test-secret-key-32chars!!"
    s.jwt_algorithm = "HS256"
    return s


@pytest.mark.asyncio
async def test_refresh_invalid_token() -> None:
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=None)
    with pytest.raises(HTTPException) as exc:
        await auth_service.refresh(
            db,
            raw_refresh="not-a-real-token",
            settings=_settings(),
            ip="127.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 401
    assert exc.value.detail == "Invalid refresh"


@pytest.mark.asyncio
async def test_refresh_reuse_detected() -> None:
    raw, _ = new_refresh_token()
    row = SimpleNamespace(
        user_id=uuid4(),
        family_id=uuid4(),
        token_hash=hash_token(raw),
        revoked_at=datetime.now(UTC) - timedelta(minutes=1),
        expires_at=datetime.now(UTC) + timedelta(days=7),
        replaced_by=None,
    )
    user = SimpleNamespace(id=row.user_id, token_version=3)
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=row)
    db.get = AsyncMock(return_value=user)
    db.execute = AsyncMock()
    db.commit = AsyncMock()

    with pytest.raises(HTTPException) as exc:
        await auth_service.refresh(
            db,
            raw_refresh=raw,
            settings=_settings(),
            ip="127.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 401
    assert exc.value.detail == "Refresh reuse detected"
    assert user.token_version == 4


@pytest.mark.asyncio
async def test_refresh_expired() -> None:
    raw, _ = new_refresh_token()
    row = SimpleNamespace(
        user_id=uuid4(),
        family_id=uuid4(),
        token_hash=hash_token(raw),
        revoked_at=None,
        expires_at=datetime.now(UTC) - timedelta(minutes=5),
        replaced_by=None,
    )
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=row)

    with pytest.raises(HTTPException) as exc:
        await auth_service.refresh(
            db,
            raw_refresh=raw,
            settings=_settings(),
            ip="127.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 401
    assert exc.value.detail == "Refresh expired"


@pytest.mark.asyncio
async def test_refresh_inactive_user() -> None:
    raw, _ = new_refresh_token()
    row = SimpleNamespace(
        user_id=uuid4(),
        family_id=uuid4(),
        token_hash=hash_token(raw),
        revoked_at=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
        replaced_by=None,
    )
    user = SimpleNamespace(
        id=row.user_id,
        organization_id=uuid4(),
        status="disabled",
        token_version=1,
    )
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=row)
    db.get = AsyncMock(return_value=user)

    with pytest.raises(HTTPException) as exc:
        await auth_service.refresh(
            db,
            raw_refresh=raw,
            settings=_settings(),
            ip="127.0.0.1",
            user_agent="test",
        )
    assert exc.value.status_code == 401
    assert exc.value.detail == "User inactive"
