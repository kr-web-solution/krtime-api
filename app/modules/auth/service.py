"""Login, refresh rotation, logout, sessions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
    validate_password_strength,
    verify_password,
)
from app.core.valkey import get_valkey
from app.models import Employee, LoginAttempt, RefreshToken, User
from app.modules.audit.service import write_audit

GENERIC_LOGIN_ERROR = "Invalid email or password"


async def _rate_limited(email: str, ip: str | None) -> bool:
    try:
        r = get_valkey()
        email_key = f"login:email:{email.lower()}"
        ip_key = f"login:ip:{ip or 'unknown'}"
        ecount = int(await r.get(email_key) or 0)
        icount = int(await r.get(ip_key) or 0)
        return ecount >= 8 or icount >= 30
    except Exception:  # noqa: BLE001
        return False


async def _bump_rate(email: str, ip: str | None) -> None:
    try:
        r = get_valkey()
        email_key = f"login:email:{email.lower()}"
        ip_key = f"login:ip:{ip or 'unknown'}"
        pipe = r.pipeline()
        pipe.incr(email_key)
        pipe.expire(email_key, 900)
        pipe.incr(ip_key)
        pipe.expire(ip_key, 900)
        await pipe.execute()
    except Exception:  # noqa: BLE001
        pass


async def login(
    db: AsyncSession,
    *,
    email: str | None = None,
    phone: str | None = None,
    identifier: str | None = None,
    password: str,
    settings: Settings,
    ip: str | None,
    user_agent: str | None,
) -> tuple[str, str, User, uuid.UUID]:
    from app.core.phone import looks_like_phone, normalize_phone

    raw_id = (identifier or phone or email or "").strip()
    rate_key = raw_id.lower()
    if await _rate_limited(rate_key, ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts",
        )

    user: User | None = None
    if looks_like_phone(raw_id) or phone:
        norm = normalize_phone(phone or raw_id)
        if norm:
            user = await db.scalar(
                select(User).where(User.phone == norm, User.deleted_at.is_(None))
            )
            # Also try raw digits match for older rows
            if user is None:
                user = await db.scalar(
                    select(User).where(User.phone == raw_id.strip(), User.deleted_at.is_(None))
                )
    if user is None and ("@" in raw_id or email):
        mail = (email or raw_id).strip().lower()
        user = await db.scalar(
            select(User).where(User.email == mail, User.deleted_at.is_(None))
        )

    ok = (
        user is not None
        and user.status == "active"
        and verify_password(password, user.password_hash)
    )
    db.add(
        LoginAttempt(
            email=rate_key[:255],
            ip_address=ip,
            success=bool(ok),
            reason=None if ok else "invalid",
            created_at=datetime.now(UTC),
        )
    )
    if not ok:
        await _bump_rate(rate_key, ip)
        await db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=GENERIC_LOGIN_ERROR)

    assert user is not None
    session_id = uuid.uuid4()
    raw_refresh, refresh_hash = new_refresh_token()
    family_id = uuid.uuid4()
    expires = datetime.now(UTC) + timedelta(days=settings.refresh_token_days)
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=family_id,
            token_hash=refresh_hash,
            expires_at=expires,
            created_ip=ip,
            user_agent=user_agent,
            created_at=datetime.now(UTC),
        )
    )
    user.last_login_at = datetime.now(UTC)
    access = create_access_token(
        user_id=user.id,
        organization_id=user.organization_id,
        session_id=session_id,
        token_version=user.token_version,
    )
    await write_audit(
        db,
        organization_id=user.organization_id,
        actor_user_id=user.id,
        action="auth.login",
        entity_type="user",
        entity_id=str(user.id),
        ip=ip,
        user_agent=user_agent,
    )
    await db.commit()
    return access, raw_refresh, user, session_id


async def refresh(
    db: AsyncSession,
    *,
    raw_refresh: str,
    settings: Settings,
    ip: str | None,
    user_agent: str | None,
) -> tuple[str, str, User, uuid.UUID]:
    token_hash = hash_token(raw_refresh)
    row = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh")

    # Reuse detection
    if row.revoked_at is not None:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id)
            .values(revoked_at=datetime.now(UTC))
        )
        user = await db.get(User, row.user_id)
        if user:
            user.token_version += 1
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh reuse detected",
        )

    if row.expires_at < datetime.now(UTC):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh expired")

    user = await db.get(User, row.user_id)
    if user is None or user.status != "active":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User inactive")

    new_raw, new_hash = new_refresh_token()
    new_id = uuid.uuid4()
    row.revoked_at = datetime.now(UTC)
    row.replaced_by = new_id
    db.add(
        RefreshToken(
            id=new_id,
            user_id=user.id,
            family_id=row.family_id,
            token_hash=new_hash,
            expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
            created_ip=ip,
            user_agent=user_agent,
            created_at=datetime.now(UTC),
        )
    )
    session_id = uuid.uuid4()
    access = create_access_token(
        user_id=user.id,
        organization_id=user.organization_id,
        session_id=session_id,
        token_version=user.token_version,
    )
    await db.commit()
    return access, new_raw, user, session_id


async def logout(db: AsyncSession, *, raw_refresh: str | None, user: User | None) -> None:
    if raw_refresh:
        token_hash = hash_token(raw_refresh)
        row = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
        if row and row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
    if user:
        await write_audit(
            db,
            organization_id=user.organization_id,
            actor_user_id=user.id,
            action="auth.logout",
            entity_type="user",
            entity_id=str(user.id),
        )
    await db.commit()


async def change_password(
    db: AsyncSession,
    *,
    user: User,
    current_password: str,
    new_password: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, str, User, uuid.UUID]:
    """Update password, revoke old sessions, and mint a fresh access+refresh pair."""
    if not verify_password(current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password incorrect",
        )
    err = validate_password_strength(new_password)
    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    user.token_version += 1
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await write_audit(
        db,
        organization_id=user.organization_id,
        actor_user_id=user.id,
        action="auth.password_change",
        entity_type="user",
        entity_id=str(user.id),
    )
    # Issue a new session so clients can continue without a second login.
    settings = get_settings()
    session_id = uuid.uuid4()
    raw_refresh, refresh_hash = new_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=refresh_hash,
            expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
            created_ip=ip,
            user_agent=user_agent,
            created_at=datetime.now(UTC),
        )
    )
    access = create_access_token(
        user_id=user.id,
        organization_id=user.organization_id,
        session_id=session_id,
        token_version=user.token_version,
    )
    await db.commit()
    return access, raw_refresh, user, session_id


async def me_payload(db: AsyncSession, user: User) -> dict:
    from datetime import date

    from app.models import Role, UserRole
    from app.modules.rbac.service import (
        Actor,
        actor_office_scopes,
        is_super_admin,
        load_grants,
    )

    emp_id = await db.scalar(select(Employee.id).where(Employee.user_id == user.id))
    actor = Actor(
        user_id=user.id,
        organization_id=user.organization_id,
        employee_id=emp_id,
        permission_version=user.permission_version,
    )
    grants = await load_grants(db, actor)
    sa = await is_super_admin(db, actor)
    offices = await actor_office_scopes(db, actor)
    today = date.today()
    role_names = list(
        (
            await db.scalars(
                select(Role.name)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(
                    UserRole.user_id == user.id,
                    Role.is_active.is_(True),
                    UserRole.effective_from <= today,
                    (UserRole.effective_to.is_(None)) | (UserRole.effective_to >= today),
                )
            )
        ).all()
    )
    return {
        "id": str(user.id),
        "email": user.email,
        "phone": user.phone,
        "gender": user.gender,
        "full_name": user.full_name,
        "organization_id": str(user.organization_id),
        "employee_id": str(emp_id) if emp_id else None,
        "must_change_password": user.must_change_password,
        "permissions": grants,
        "office_ids": [str(o) for o in offices],
        "roles": role_names,
        "is_super_admin": sa,
    }
