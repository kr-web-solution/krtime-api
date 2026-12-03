from __future__ import annotations

import secrets
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import (
    Employee,
    EmployeeOfficeAssignment,
    Office,
    Permission,
    Role,
    RolePermission,
    Shift,
    User,
    UserRole,
)
from app.modules.audit.service import write_audit
from app.modules.rbac.service import Actor, can_grant_permission, invalidate_user_perms, load_grants
from app.modules.rbac.super_admin_guard import (
    assert_can_deactivate_super_admin_role,
    assert_can_revoke_super_admin_assignment,
)

router = APIRouter(prefix="/api/v1", tags=["rbac"])


class PermissionOut(BaseModel):
    code: str
    module: str
    description: str
    allowed_scopes: list[str]


class RolePermissionOut(BaseModel):
    permission_code: str
    max_scope: str


class RolePermissionIn(BaseModel):
    permission_code: str
    max_scope: str


class RoleOut(BaseModel):
    id: str
    name: str
    description: str | None
    is_system_template: bool
    is_active: bool
    is_super_admin: bool
    sort_order: int = 100
    assignment_count: int = 0
    permissions: list[RolePermissionOut] = []


class RoleCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str | None = None
    permissions: list[RolePermissionIn] | None = None


class RoleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = None
    is_active: bool | None = None


class RolePermissionsUpdate(BaseModel):
    permissions: list[RolePermissionIn]


class RoleReorderIn(BaseModel):
    role_ids: list[str] = Field(min_length=1)


class AssignmentCreate(BaseModel):
    user_id: str
    role_id: str
    scope_type: str = "ORGANIZATION"
    scope_office_id: str | None = None
    shift_id: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None


class AssignmentOut(BaseModel):
    id: str
    user_id: str
    user_email: str
    user_full_name: str
    role_id: str
    role_name: str
    scope_type: str
    scope_office_id: str | None
    effective_from: date | None
    effective_to: date | None


class EffectivePermOut(BaseModel):
    user_id: str
    grants: dict[str, str]


class MessageOut(BaseModel):
    message: str


async def _is_super_admin(db: AsyncSession, user_id: UUID) -> bool:
    return (
        await db.scalar(
            select(Role.id)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(
                UserRole.user_id == user_id,
                Role.is_super_admin.is_(True),
                Role.is_active.is_(True),
            )
            .limit(1)
        )
        is not None
    )


async def _org_role(db: AsyncSession, role_id: UUID, organization_id: UUID) -> Role:
    role = await db.get(Role, role_id)
    if role is None or role.organization_id != organization_id:
        raise HTTPException(status_code=404, detail="Role not found")
    return role


async def _assignment_counts(db: AsyncSession, role_ids: list[UUID]) -> dict[UUID, int]:
    if not role_ids:
        return {}
    rows = (
        await db.execute(
            select(UserRole.role_id, func.count())
            .where(UserRole.role_id.in_(role_ids))
            .group_by(UserRole.role_id)
        )
    ).all()
    return {role_id: int(count) for role_id, count in rows}


async def _role_permissions(db: AsyncSession, role_id: UUID) -> list[RolePermissionOut]:
    rows = (
        await db.scalars(
            select(RolePermission)
            .where(RolePermission.role_id == role_id)
            .order_by(RolePermission.permission_code)
        )
    ).all()
    return [
        RolePermissionOut(permission_code=row.permission_code, max_scope=row.max_scope)
        for row in rows
    ]


def _to_role_out(
    role: Role,
    *,
    assignment_count: int = 0,
    permissions: list[RolePermissionOut] | None = None,
) -> RoleOut:
    return RoleOut(
        id=str(role.id),
        name=role.name,
        description=role.description,
        is_system_template=role.is_system_template,
        is_active=role.is_active,
        is_super_admin=role.is_super_admin,
        sort_order=int(getattr(role, "sort_order", 100) if getattr(role, "sort_order", None) is not None else 100),
        assignment_count=assignment_count,
        permissions=permissions or [],
    )


async def _assert_unique_role_name(
    db: AsyncSession,
    *,
    organization_id: UUID,
    name: str,
    exclude_role_id: UUID | None = None,
) -> None:
    stmt = select(Role.id).where(
        Role.organization_id == organization_id,
        func.lower(Role.name) == name.strip().lower(),
    )
    if exclude_role_id is not None:
        stmt = stmt.where(Role.id != exclude_role_id)
    existing = await db.scalar(stmt)
    if existing is not None:
        raise HTTPException(status_code=409, detail="A role with this name already exists")


async def _replace_role_permissions(
    db: AsyncSession,
    *,
    role: Role,
    current: CurrentUser,
    items: list[RolePermissionIn],
) -> None:
    if role.is_super_admin:
        raise HTTPException(status_code=400, detail="Cannot edit Super Admin permissions")
    grants = await load_grants(db, current.actor)
    is_super = await _is_super_admin(db, current.user.id)
    for item in items:
        if not can_grant_permission(
            grants, item.permission_code, item.max_scope, is_super_admin=is_super
        ):
            raise HTTPException(
                status_code=403,
                detail=f"Cannot grant {item.permission_code} at {item.max_scope}",
            )
        perm = await db.get(Permission, item.permission_code)
        if perm is None:
            raise HTTPException(status_code=400, detail=f"Unknown permission: {item.permission_code}")
        if item.max_scope not in list(perm.allowed_scopes):
            raise HTTPException(
                status_code=400,
                detail=f"{item.permission_code} does not allow scope {item.max_scope}",
            )
    existing = (
        await db.scalars(select(RolePermission).where(RolePermission.role_id == role.id))
    ).all()
    before = [{"code": e.permission_code, "scope": e.max_scope} for e in existing]
    await db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    await db.flush()
    seen: set[str] = set()
    for item in items:
        if item.permission_code in seen:
            continue
        seen.add(item.permission_code)
        db.add(
            RolePermission(
                role_id=role.id,
                permission_code=item.permission_code,
                max_scope=item.max_scope,
            )
        )
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="roles.permissions.update",
        entity_type="role",
        entity_id=str(role.id),
        before={"permissions": before},
        after={"permissions": [p.model_dump() for p in items]},
    )
    user_ids = (
        await db.scalars(select(UserRole.user_id).where(UserRole.role_id == role.id))
    ).all()
    for uid in user_ids:
        await invalidate_user_perms(db, uid)


@router.get("/permissions", response_model=list[PermissionOut])
async def list_permissions(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("roles.view"))],
) -> list[PermissionOut]:
    rows = (await db.scalars(select(Permission).order_by(Permission.module, Permission.code))).all()
    return [
        PermissionOut(
            code=r.code,
            module=r.module,
            description=r.description,
            allowed_scopes=list(r.allowed_scopes),
        )
        for r in rows
    ]


@router.get("/roles", response_model=list[RoleOut])
async def list_roles(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[RoleOut]:
    """roles.view sees full catalog; employees.create / role_assignments.manage get assignable names."""
    from app.modules.rbac.service import is_super_admin, load_grants

    grants = await load_grants(db, current.actor)
    can_view = "roles.view" in grants or await is_super_admin(db, current.actor)
    can_assign = (
        "employees.create" in grants
        or "role_assignments.manage" in grants
        or can_view
    )
    if not can_assign:
        raise HTTPException(status_code=403, detail="Forbidden")
    rows = (
        await db.scalars(
            select(Role)
            .where(Role.organization_id == current.actor.organization_id)
            .order_by(Role.sort_order.asc(), Role.name.asc())
        )
    ).all()
    if not can_view:
        # Managers creating people only need non–super-admin active roles.
        rows = [r for r in rows if r.is_active and not r.is_super_admin]
    counts = await _assignment_counts(db, [r.id for r in rows]) if can_view else {}
    out: list[RoleOut] = []
    for role in rows:
        out.append(
            _to_role_out(
                role,
                assignment_count=counts.get(role.id, 0) if can_view else 0,
                permissions=await _role_permissions(db, role.id) if can_view else [],
            )
        )
    return out


list_roles.__permission__ = "roles.view"  # type: ignore[attr-defined]


@router.get("/roles/{role_id}", response_model=RoleOut)
async def get_role(
    role_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("roles.view"))],
) -> RoleOut:
    role = await _org_role(db, role_id, current.actor.organization_id)
    counts = await _assignment_counts(db, [role.id])
    return _to_role_out(
        role,
        assignment_count=counts.get(role.id, 0),
        permissions=await _role_permissions(db, role.id),
    )


@router.post("/roles", response_model=RoleOut, status_code=201)
async def create_role(
    payload: RoleCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("roles.create"))],
) -> RoleOut:
    name = payload.name.strip()
    await _assert_unique_role_name(
        db, organization_id=current.actor.organization_id, name=name
    )
    max_order = await db.scalar(
        select(func.max(Role.sort_order)).where(
            Role.organization_id == current.actor.organization_id
        )
    )
    role = Role(
        organization_id=current.actor.organization_id,
        name=name,
        description=payload.description.strip() if payload.description else None,
        is_system_template=False,
        is_active=True,
        is_super_admin=False,
        sort_order=(max_order or 0) + 10,
    )
    db.add(role)
    await db.flush()
    if payload.permissions:
        await _replace_role_permissions(
            db, role=role, current=current, items=payload.permissions
        )
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="roles.create",
        entity_type="role",
        entity_id=str(role.id),
        after={"name": role.name},
    )
    await db.commit()
    await db.refresh(role)
    return _to_role_out(
        role,
        assignment_count=0,
        permissions=await _role_permissions(db, role.id),
    )


@router.patch("/roles/{role_id}", response_model=RoleOut)
async def update_role(
    role_id: UUID,
    payload: RoleUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("roles.update"))],
) -> RoleOut:
    role = await _org_role(db, role_id, current.actor.organization_id)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is not None:
        name = data["name"].strip()
        await _assert_unique_role_name(
            db,
            organization_id=current.actor.organization_id,
            name=name,
            exclude_role_id=role.id,
        )
        role.name = name
    if "description" in data:
        desc = data["description"]
        role.description = desc.strip() if isinstance(desc, str) and desc.strip() else None
    if "is_active" in data and data["is_active"] is not None:
        if data["is_active"] is False:
            await assert_can_deactivate_super_admin_role(
                db, organization_id=current.actor.organization_id, role=role
            )
        role.is_active = bool(data["is_active"])
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="roles.update",
        entity_type="role",
        entity_id=str(role.id),
        after=data,
    )
    await db.commit()
    await db.refresh(role)
    counts = await _assignment_counts(db, [role.id])
    return _to_role_out(
        role,
        assignment_count=counts.get(role.id, 0),
        permissions=await _role_permissions(db, role.id),
    )


@router.delete("/roles/{role_id}", response_model=MessageOut)
async def delete_role(
    role_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("roles.delete"))],
) -> MessageOut:
    role = await _org_role(db, role_id, current.actor.organization_id)
    if role.is_super_admin:
        raise HTTPException(status_code=400, detail="Cannot delete the Super Admin role")
    assigned = int(
        await db.scalar(
            select(func.count()).select_from(UserRole).where(UserRole.role_id == role.id)
        )
        or 0
    )
    if assigned:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete a role that is still assigned to users",
        )
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="roles.delete",
        entity_type="role",
        entity_id=str(role.id),
        before={"name": role.name},
    )
    await db.delete(role)
    await db.commit()
    return MessageOut(message="Role deleted")


@router.put("/roles/reorder", response_model=MessageOut)
async def reorder_roles(
    payload: RoleReorderIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("roles.update"))],
) -> MessageOut:
    """Discord-style hierarchy: first id = top (most powerful). Super Admin stays at 0."""
    org_id = current.actor.organization_id
    roles = list(
        (
            await db.scalars(select(Role).where(Role.organization_id == org_id))
        ).all()
    )
    by_id = {str(r.id): r for r in roles}
    order = 10
    for rid in payload.role_ids:
        role = by_id.get(rid)
        if role is None:
            continue
        if role.is_super_admin:
            role.sort_order = 0
            continue
        role.sort_order = order
        order += 10
    await write_audit(
        db,
        organization_id=org_id,
        actor_user_id=current.user.id,
        action="roles.reorder",
        entity_type="role",
        entity_id=str(org_id),
        after={"role_ids": payload.role_ids},
    )
    await db.commit()
    return MessageOut(message="Roles reordered")


@router.put("/roles/{role_id}/permissions", response_model=MessageOut)
async def set_role_permissions(
    role_id: UUID,
    payload: RolePermissionsUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("permissions.assign"))],
) -> MessageOut:
    role = await _org_role(db, role_id, current.actor.organization_id)
    await _replace_role_permissions(
        db, role=role, current=current, items=payload.permissions
    )
    await db.commit()
    return MessageOut(message="Permissions updated")


@router.post("/roles/{role_id}/deactivate", response_model=MessageOut)
async def deactivate_role(
    role_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("roles.update"))],
) -> MessageOut:
    role = await db.get(Role, role_id)
    if role is None or role.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Role not found")
    await assert_can_deactivate_super_admin_role(
        db, organization_id=current.actor.organization_id, role=role
    )
    role.is_active = False
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="roles.deactivate",
        entity_type="role",
        entity_id=str(role.id),
    )
    await db.commit()
    return MessageOut(message="Role deactivated")


@router.get("/role-assignments", response_model=list[AssignmentOut])
async def list_role_assignments(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("role_assignments.manage"))],
    office_id: str | None = None,
) -> list[AssignmentOut]:
    q = (
        select(UserRole, User, Role)
        .join(User, User.id == UserRole.user_id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            User.organization_id == current.actor.organization_id,
            Role.organization_id == current.actor.organization_id,
            User.deleted_at.is_(None),
        )
        .order_by(User.full_name, Role.name)
    )
    if office_id:
        q = q.where(UserRole.scope_office_id == UUID(office_id))
    rows = (await db.execute(q)).all()
    return [
        AssignmentOut(
            id=str(ur.id),
            user_id=str(user.id),
            user_email=user.email,
            user_full_name=user.full_name,
            role_id=str(role.id),
            role_name=role.name,
            scope_type=ur.scope_type,
            scope_office_id=str(ur.scope_office_id) if ur.scope_office_id else None,
            effective_from=ur.effective_from,
            effective_to=ur.effective_to,
        )
        for ur, user, role in rows
    ]


@router.delete("/role-assignments/{assignment_id}", response_model=MessageOut)
async def revoke_role_assignment(
    assignment_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("role_assignments.manage"))],
) -> MessageOut:
    row = await db.get(UserRole, assignment_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Assignment not found")
    role = await db.get(Role, row.role_id)
    if role is None or role.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Assignment not found")
    await assert_can_revoke_super_admin_assignment(
        db,
        organization_id=current.actor.organization_id,
        role_id=row.role_id,
    )
    user_id = row.user_id
    await db.delete(row)
    await invalidate_user_perms(db, user_id)
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="role_assignments.revoke",
        entity_type="user_role",
        entity_id=str(assignment_id),
        after={"user_id": str(user_id), "role_id": str(role.id)},
    )
    await db.commit()
    return MessageOut(message="Role assignment revoked")


@router.post("/role-assignments", response_model=MessageOut, status_code=201)
async def assign_role(
    payload: AssignmentCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("role_assignments.manage"))],
) -> MessageOut:
    if payload.user_id == str(current.user.id):
        raise HTTPException(status_code=403, detail="Cannot assign a role to yourself")
    target = await db.get(User, UUID(payload.user_id))
    role = await db.get(Role, UUID(payload.role_id))
    if target is None or role is None:
        raise HTTPException(status_code=404, detail="User or role not found")
    if (
        target.organization_id != current.actor.organization_id
        or role.organization_id != current.actor.organization_id
    ):
        raise HTTPException(status_code=403, detail="Cross-organization forbidden")

    # Hierarchy: nobody assigns Super Admin; non–Super Admins may only assign Worker.
    if role.is_super_admin or role.name == "Super Admin":
        raise HTTPException(status_code=403, detail="Cannot assign Super Admin role")
    granter_is_super = await _is_super_admin(db, current.user.id)
    if not granter_is_super and role.name not in {"Employee", "Worker"}:
        raise HTTPException(
            status_code=403,
            detail="Office Managers may only assign Worker role",
        )

    scope_type = (payload.scope_type or "ORGANIZATION").upper()
    scope_office_id: UUID | None = None
    if scope_type == "OFFICE":
        if not payload.scope_office_id:
            raise HTTPException(
                status_code=400,
                detail="scope_office_id is required when scope_type is OFFICE",
            )
        office = await db.get(Office, UUID(payload.scope_office_id))
        if (
            office is None
            or office.organization_id != current.actor.organization_id
            or office.deleted_at is not None
        ):
            raise HTTPException(status_code=400, detail="Invalid scope_office_id for this organization")
        scope_office_id = office.id
    elif payload.scope_office_id:
        raise HTTPException(
            status_code=400,
            detail="scope_office_id is only allowed when scope_type is OFFICE",
        )

    dup_q = select(UserRole.id).where(
        UserRole.user_id == target.id,
        UserRole.role_id == role.id,
        UserRole.scope_type == scope_type,
        UserRole.effective_to.is_(None),
    )
    if scope_office_id is None:
        dup_q = dup_q.where(UserRole.scope_office_id.is_(None))
    else:
        dup_q = dup_q.where(UserRole.scope_office_id == scope_office_id)
    if await db.scalar(dup_q) is not None:
        raise HTTPException(
            status_code=409,
            detail="This role is already assigned to the user for that scope",
        )

    row = UserRole(
        user_id=target.id,
        role_id=role.id,
        scope_type=scope_type,
        scope_office_id=scope_office_id,
        effective_from=payload.effective_from or date.today(),
        effective_to=payload.effective_to,
        assigned_by=current.user.id,
    )
    db.add(row)

    # Office Manager must be able to punch: ensure linked Employee + PRIMARY assignment.
    if role.name in {"Office Manager", "Office Admin"} and scope_office_id is not None:
        shift_uuid: UUID | None = None
        if payload.shift_id:
            shift_row = await db.get(Shift, UUID(payload.shift_id))
            if (
                shift_row is None
                or shift_row.organization_id != target.organization_id
                or not shift_row.is_active
            ):
                raise HTTPException(status_code=400, detail="Invalid shift_id")
            shift_uuid = shift_row.id
        emp = await db.scalar(select(Employee).where(Employee.user_id == target.id))
        if emp is None:
            code = f"OM-{str(target.id).replace('-', '')[:8].upper()}"
            existing_code = await db.scalar(
                select(Employee.id).where(
                    Employee.organization_id == target.organization_id,
                    Employee.employee_code == code,
                )
            )
            if existing_code is not None:
                code = f"OM-{secrets.token_hex(4).upper()}"
            emp = Employee(
                organization_id=target.organization_id,
                user_id=target.id,
                employee_code=code,
                full_name=target.full_name,
                email=target.email,
                employment_type="full_time",
                employment_status="active",
                primary_office_id=scope_office_id,
                default_shift_id=shift_uuid,
                joining_date=date.today(),
            )
            db.add(emp)
            await db.flush()
        else:
            if emp.primary_office_id is None:
                emp.primary_office_id = scope_office_id
            if shift_uuid is not None:
                emp.default_shift_id = shift_uuid
        existing_assign = await db.scalar(
            select(EmployeeOfficeAssignment).where(
                EmployeeOfficeAssignment.employee_id == emp.id,
                EmployeeOfficeAssignment.kind == "PRIMARY",
                EmployeeOfficeAssignment.effective_to.is_(None),
            )
        )
        if existing_assign is None:
            db.add(
                EmployeeOfficeAssignment(
                    employee_id=emp.id,
                    office_id=emp.primary_office_id or scope_office_id,
                    kind="PRIMARY",
                    effective_from=date.today(),
                    effective_to=None,
                    shift_id=shift_uuid or emp.default_shift_id,
                )
            )
        elif shift_uuid is not None:
            existing_assign.shift_id = shift_uuid

    await invalidate_user_perms(db, target.id)
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="role_assignments.create",
        entity_type="user_role",
        entity_id=str(target.id),
        after=payload.model_dump(),
    )
    await db.commit()
    return MessageOut(message="Role assigned")


@router.get("/users/{user_id}/effective-permissions", response_model=EffectivePermOut)
async def effective_permissions(
    user_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("roles.view"))],
) -> EffectivePermOut:
    user = await db.get(User, user_id)
    if user is None or user.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    actor = Actor(
        user_id=user.id,
        organization_id=user.organization_id,
        employee_id=None,
        permission_version=user.permission_version,
    )
    grants = await load_grants(db, actor)
    return EffectivePermOut(user_id=str(user.id), grants=grants)
