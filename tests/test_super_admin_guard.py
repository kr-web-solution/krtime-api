"""Last Super Admin cannot be removed."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.rbac.super_admin_guard import (
    assert_can_deactivate_super_admin_role,
    assert_can_revoke_super_admin_assignment,
)


@pytest.mark.asyncio
async def test_cannot_revoke_last_super_admin() -> None:
    org = uuid4()
    role_id = uuid4()
    db = AsyncMock()
    role = MagicMock()
    role.is_super_admin = True
    db.get = AsyncMock(return_value=role)

    # count_active_super_admins uses db.scalar
    db.scalar = AsyncMock(return_value=1)

    with pytest.raises(HTTPException) as exc:
        await assert_can_revoke_super_admin_assignment(
            db, organization_id=org, role_id=role_id
        )
    assert exc.value.status_code == 400
    assert "last Super Admin" in exc.value.detail


@pytest.mark.asyncio
async def test_can_revoke_when_multiple_super_admins() -> None:
    org = uuid4()
    role_id = uuid4()
    db = AsyncMock()
    role = MagicMock()
    role.is_super_admin = True
    db.get = AsyncMock(return_value=role)
    db.scalar = AsyncMock(return_value=2)
    await assert_can_revoke_super_admin_assignment(
        db, organization_id=org, role_id=role_id
    )


@pytest.mark.asyncio
async def test_cannot_deactivate_super_admin_role_with_assignments() -> None:
    org = uuid4()
    db = AsyncMock()
    role = MagicMock()
    role.is_super_admin = True
    db.scalar = AsyncMock(return_value=1)
    with pytest.raises(HTTPException) as exc:
        await assert_can_deactivate_super_admin_role(db, organization_id=org, role=role)
    assert "Cannot deactivate" in exc.value.detail
