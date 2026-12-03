"""Authorization engine + permission catalog sync."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.valkey import get_valkey
from app.models import Employee, Permission, Role, RolePermission, User, UserRole
from app.modules.rbac.catalog import PERMISSION_CATALOG, wider_scope


@dataclass
class Actor:
    user_id: UUID
    organization_id: UUID
    employee_id: UUID | None
    permission_version: int
    is_super_admin: bool = False


@dataclass
class ResourceCtx:
    organization_id: UUID
    office_id: UUID | None = None
    owner_employee_id: UUID | None = None
    team_manager_id: UUID | None = None


async def sync_permission_catalog(db: AsyncSession) -> int:
    existing = {p.code: p for p in (await db.scalars(select(Permission))).all()}
    upserted = 0
    for item in PERMISSION_CATALOG:
        row = existing.get(item.code)
        if row is None:
            db.add(
                Permission(
                    code=item.code,
                    module=item.module,
                    description=item.description,
                    allowed_scopes=list(item.allowed_scopes),
                )
            )
            upserted += 1
        else:
            row.module = item.module
            row.description = item.description
            row.allowed_scopes = list(item.allowed_scopes)
            upserted += 1
    await db.commit()
    return upserted


async def load_grants(db: AsyncSession, actor: Actor) -> dict[str, str]:
    """Return permission_code -> widest max_scope."""
    cache_key = f"perm:{actor.user_id}:{actor.permission_version}"
    try:
        cached = await get_valkey().get(cache_key)
        if cached:
            return json.loads(cached)
    except Exception:  # noqa: BLE001
        pass

    today = date.today()
    stmt = (
        select(RolePermission.permission_code, RolePermission.max_scope, Role.is_super_admin)
        .join(Role, Role.id == RolePermission.role_id)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(
            UserRole.user_id == actor.user_id,
            Role.is_active.is_(True),
            UserRole.effective_from <= today,
            (UserRole.effective_to.is_(None)) | (UserRole.effective_to >= today),
        )
    )
    grants: dict[str, str] = {}
    super_admin = False
    for code, max_scope, is_sa in (await db.execute(stmt)).all():
        if is_sa:
            super_admin = True
        if code in grants:
            grants[code] = wider_scope(grants[code], max_scope)
        else:
            grants[code] = max_scope

    if super_admin:
        for item in PERMISSION_CATALOG:
            grants[item.code] = "ORGANIZATION"
        actor.is_super_admin = True

    try:
        await get_valkey().set(cache_key, json.dumps(grants), ex=300)
    except Exception:  # noqa: BLE001
        pass
    return grants


async def invalidate_user_perms(db: AsyncSession, user_id: UUID) -> None:
    user = await db.get(User, user_id)
    if user is None:
        return
    user.permission_version += 1
    await db.flush()
    try:
        await get_valkey().delete(f"perm:{user_id}:{user.permission_version - 1}")
        await get_valkey().publish("perm_invalidate", str(user_id))
    except Exception:  # noqa: BLE001
        pass


async def authorize(db: AsyncSession, actor: Actor, permission_code: str, ctx: ResourceCtx) -> bool:
    if ctx.organization_id != actor.organization_id:
        return False
    grants = await load_grants(db, actor)
    if actor.is_super_admin or permission_code in {
        p for p, s in grants.items() if s == "ORGANIZATION"
    }:
        # re-check super via grants dump
        pass
    # Detect super admin from role flag
    today = date.today()
    sa = await db.scalar(
        select(Role.id)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(
            UserRole.user_id == actor.user_id,
            Role.is_super_admin.is_(True),
            Role.is_active.is_(True),
            UserRole.effective_from <= today,
            (UserRole.effective_to.is_(None)) | (UserRole.effective_to >= today),
        )
        .limit(1)
    )
    if sa is not None:
        return True

    held = grants.get(permission_code)
    if held is None:
        return False

    if held == "ORGANIZATION":
        return True
    if held == "OFFICE":
        office_ids = await actor_office_scopes(db, actor)
        if not office_ids:
            return False
        # List/self routes may omit X-Office-Id; handlers must still filter by office.
        if ctx.office_id is None:
            return True
        return ctx.office_id in office_ids
    if held == "TEAM":
        if ctx.owner_employee_id is None:
            return False
        if actor.employee_id is None:
            return False
        if ctx.owner_employee_id == actor.employee_id:
            return True
        emp = await db.get(Employee, ctx.owner_employee_id)
        return emp is not None and emp.reporting_manager_id == actor.employee_id
    if held == "OWN":
        return (
            ctx.owner_employee_id is not None
            and actor.employee_id is not None
            and ctx.owner_employee_id == actor.employee_id
        )
    return False


async def actor_office_scopes(db: AsyncSession, actor: Actor) -> set[UUID]:
    today = date.today()
    rows = await db.scalars(
        select(UserRole.scope_office_id).where(
            UserRole.user_id == actor.user_id,
            UserRole.scope_type == "OFFICE",
            UserRole.effective_from <= today,
            (UserRole.effective_to.is_(None)) | (UserRole.effective_to >= today),
        )
    )
    return {oid for oid in rows.all() if oid is not None}


# Back-compat alias
_actor_office_scopes = actor_office_scopes


async def is_super_admin(db: AsyncSession, actor: Actor) -> bool:
    today = date.today()
    sa = await db.scalar(
        select(Role.id)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(
            UserRole.user_id == actor.user_id,
            Role.is_super_admin.is_(True),
            Role.is_active.is_(True),
            UserRole.effective_from <= today,
            (UserRole.effective_to.is_(None)) | (UserRole.effective_to >= today),
        )
        .limit(1)
    )
    return sa is not None


async def office_filter_for_permission(
    db: AsyncSession, actor: Actor, permission_code: str
) -> set[UUID] | None:
    """Return office IDs to filter by, or None when org-wide (no filter)."""
    if await is_super_admin(db, actor):
        return None
    grants = await load_grants(db, actor)
    held = grants.get(permission_code)
    if held is None:
        # No grant → no offices (deny-all filter), not org-wide.
        return set()
    if held == "ORGANIZATION":
        return None
    return await actor_office_scopes(db, actor)


async def assert_office_access(
    db: AsyncSession,
    actor: Actor,
    permission_code: str,
    office_id: UUID,
) -> None:
    """Raise HTTP 403 if actor cannot act on office under permission scope."""
    from fastapi import HTTPException, status

    allowed = await office_filter_for_permission(db, actor, permission_code)
    if allowed is not None and office_id not in allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Office out of scope")


def can_grant_permission(
    granter_grants: dict[str, str],
    permission_code: str,
    max_scope: str,
    *,
    is_super_admin: bool,
) -> bool:
    if is_super_admin:
        return True
    held = granter_grants.get(permission_code)
    if held is None:
        return False
    from app.modules.rbac.catalog import scope_at_most

    return scope_at_most(held, max_scope)
