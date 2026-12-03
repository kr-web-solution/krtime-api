"""Last Super Admin protection — Part 17.1 #7."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Role, UserRole


async def count_active_super_admins(
    db: AsyncSession, *, organization_id: UUID
) -> int:
    today = date.today()
    return int(
        await db.scalar(
            select(func.count())
            .select_from(UserRole)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                Role.organization_id == organization_id,
                Role.is_super_admin.is_(True),
                Role.is_active.is_(True),
                UserRole.effective_from <= today,
                (UserRole.effective_to.is_(None)) | (UserRole.effective_to >= today),
            )
        )
        or 0
    )


async def assert_can_revoke_super_admin_assignment(
    db: AsyncSession,
    *,
    organization_id: UUID,
    role_id: UUID,
) -> None:
    role = await db.get(Role, role_id)
    if role is None or not role.is_super_admin:
        return
    n = await count_active_super_admins(db, organization_id=organization_id)
    if n <= 1:
        raise HTTPException(
            status_code=400,
            detail="Cannot remove the last Super Admin",
        )


async def assert_can_deactivate_super_admin_role(
    db: AsyncSession,
    *,
    organization_id: UUID,
    role: Role,
) -> None:
    if not role.is_super_admin:
        return
    n = await count_active_super_admins(db, organization_id=organization_id)
    if n >= 1:
        raise HTTPException(
            status_code=400,
            detail="Cannot deactivate Super Admin role while assignments exist",
        )
