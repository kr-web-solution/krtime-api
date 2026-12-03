from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.core.security import hash_password, validate_password_strength
from app.models import Role, User, UserRole
from app.modules.audit.service import write_audit
from app.modules.rbac.service import invalidate_user_perms
from app.modules.users.schemas import UserCreate, UserOut, UserRoleSummary, UserUpdate

router = APIRouter(prefix="/api/v1/users", tags=["users"])


def release_user_email(user: User) -> None:
    """Free org+email unique slot after soft-delete so the address can be reused."""
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    # Keep under String(255); preserve original for audit trails in the suffix.
    freed = f"deleted.{stamp}.{user.id.hex[:8]}.{user.email}"
    user.email = freed[:255]


def _role_summary(assignment: UserRole, role: Role) -> UserRoleSummary:
    return UserRoleSummary(
        assignment_id=str(assignment.id),
        role_id=str(role.id),
        role_name=role.name,
        scope_type=assignment.scope_type,
        scope_office_id=str(assignment.scope_office_id)
        if assignment.scope_office_id
        else None,
    )


async def _user_out(db: AsyncSession, user: User) -> UserOut:
    rows = (
        await db.execute(
            select(UserRole, Role)
            .join(Role, Role.id == UserRole.role_id)
            .where(UserRole.user_id == user.id, Role.is_active.is_(True))
        )
    ).all()
    return UserOut(
        id=str(user.id),
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        must_change_password=user.must_change_password,
        roles=[_role_summary(ur, role) for ur, role in rows],
    )


@router.get("", response_model=list[UserOut])
async def list_users(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> list[UserOut]:
    users = (
        await db.scalars(
            select(User)
            .where(
                User.organization_id == current.actor.organization_id,
                User.deleted_at.is_(None),
            )
            .order_by(User.full_name)
        )
    ).all()
    return [await _user_out(db, u) for u in users]


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> UserOut:
    err = validate_password_strength(payload.password)
    if err:
        raise HTTPException(status_code=400, detail=err)
    email = str(payload.email).lower()
    org_id = current.actor.organization_id

    existing = await db.scalar(
        select(User).where(
            User.organization_id == org_id,
            User.email == email,
        )
    )
    # Soft-deleted / previously disabled login → restore so email can be reused
    if existing is not None and (
        existing.deleted_at is not None or existing.status in {"disabled", "locked"}
    ):
        existing.deleted_at = None
        existing.full_name = payload.full_name.strip()
        existing.password_hash = hash_password(payload.password)
        existing.must_change_password = payload.must_change_password
        existing.status = "active"
        existing.token_version += 1
        await write_audit(
            db,
            organization_id=org_id,
            actor_user_id=current.user.id,
            action="users.restore",
            entity_type="user",
            entity_id=str(existing.id),
            after={"email": existing.email, "full_name": existing.full_name},
        )
        await invalidate_user_perms(db, existing.id)
        await db.commit()
        await db.refresh(existing)
        return await _user_out(db, existing)

    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )

    user = User(
        organization_id=org_id,
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        must_change_password=payload.must_change_password,
        status="active",
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        ) from exc
    await write_audit(
        db,
        organization_id=org_id,
        actor_user_id=current.user.id,
        action="users.create",
        entity_type="user",
        entity_id=str(user.id),
        after={"email": user.email, "full_name": user.full_name},
    )
    await invalidate_user_perms(db, user.id)
    await db.commit()
    await db.refresh(user)
    return await _user_out(db, user)


@router.get("/{user_id}", response_model=UserOut)
async def get_user(
    user_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> UserOut:
    user = await db.get(User, user_id)
    if (
        user is None
        or user.organization_id != current.actor.organization_id
        or user.deleted_at is not None
    ):
        raise HTTPException(status_code=404, detail="User not found")
    return await _user_out(db, user)


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: UUID,
    payload: UserUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> UserOut:
    user = await db.get(User, user_id)
    if (
        user is None
        or user.organization_id != current.actor.organization_id
        or user.deleted_at is not None
    ):
        raise HTTPException(status_code=404, detail="User not found")
    data = payload.model_dump(exclude_unset=True)
    if "password" in data and data["password"]:
        err = validate_password_strength(data["password"])
        if err:
            raise HTTPException(status_code=400, detail=err)
        user.password_hash = hash_password(data.pop("password"))
    if "email" in data and data["email"] is not None:
        user.email = str(data.pop("email")).lower()
    if "full_name" in data and data["full_name"] is not None:
        user.full_name = data.pop("full_name").strip()
    for key, value in data.items():
        setattr(user, key, value)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        ) from exc
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="users.update",
        entity_type="user",
        entity_id=str(user.id),
    )
    await invalidate_user_perms(db, user.id)
    await db.commit()
    await db.refresh(user)
    return await _user_out(db, user)


@router.delete("/{user_id}")
async def delete_user(
    user_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> dict:
    user = await db.get(User, user_id)
    if (
        user is None
        or user.organization_id != current.actor.organization_id
        or user.deleted_at is not None
    ):
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == current.user.id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")
    # Block deleting Super Admin accounts unless actor is Super Admin deleting another
    target_is_sa = (
        await db.scalar(
            select(Role.id)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(
                UserRole.user_id == user.id,
                Role.is_super_admin.is_(True),
                Role.is_active.is_(True),
            )
            .limit(1)
        )
        is not None
    )
    if target_is_sa:
        raise HTTPException(status_code=403, detail="Cannot delete Super Admin")
    user.deleted_at = datetime.now(UTC)
    user.status = "disabled"
    user.token_version += 1
    release_user_email(user)
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="users.delete",
        entity_type="user",
        entity_id=str(user.id),
    )
    await invalidate_user_perms(db, user.id)
    await db.commit()
    return {"message": "User deleted"}
