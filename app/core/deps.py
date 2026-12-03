"""FastAPI dependencies: DB session, current user, require(permission)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.rls import set_org_context
from app.core.security import decode_access_token
from app.models import Employee, User
from app.modules.rbac.service import Actor, ResourceCtx, authorize

bearer = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    user: User
    actor: Actor
    session_id: UUID


async def get_current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    access_token_cookie: Annotated[str | None, Cookie(alias="krtime_access")] = None,
) -> CurrentUser:
    raw = None
    if credentials and credentials.credentials:
        raw = credentials.credentials
    elif access_token_cookie:
        raw = access_token_cookie
    if not raw:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    payload = decode_access_token(raw)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user_id = UUID(payload["sub"])
    org_id = UUID(payload["org"])
    session_id = UUID(payload["sid"])
    tv = int(payload["tv"])

    user = await db.get(User, user_id)
    if user is None or user.deleted_at is not None or user.status != "active":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User inactive")
    if user.organization_id != org_id or user.token_version != tv:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token revoked")

    # Force password change before other APIs (login/refresh already issued tokens).
    if user.must_change_password:
        path = request.url.path.rstrip("/") or "/"
        allowed = {
            "/api/v1/auth/me",
            "/api/v1/auth/change-password",
            "/api/v1/auth/logout",
        }
        if path not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "MUST_CHANGE_PASSWORD",
                    "detail": "Password change required before continuing",
                },
            )

    await set_org_context(db, user.organization_id)
    emp_id = await db.scalar(select(Employee.id).where(Employee.user_id == user.id))
    actor = Actor(
        user_id=user.id,
        organization_id=user.organization_id,
        employee_id=emp_id,
        permission_version=user.permission_version,
    )
    request.state.actor = actor
    return CurrentUser(user=user, actor=actor, session_id=session_id)


def require(permission: str) -> Callable:
    async def _dep(
        request: Request,
        db: Annotated[AsyncSession, Depends(get_db)],
        current: Annotated[CurrentUser, Depends(get_current_user)],
        x_office_id: Annotated[str | None, Header(alias="X-Office-Id")] = None,
    ) -> CurrentUser:
        office_id = UUID(x_office_id) if x_office_id else None
        # Default owner to the actor so OWN-scoped grants work for self-service
        # routes (leave, payslips, regularization). Routes acting on another
        # employee should set request.state.resource_ctx explicitly.
        ctx = ResourceCtx(
            organization_id=current.actor.organization_id,
            office_id=office_id,
            owner_employee_id=current.actor.employee_id,
        )
        # Allow route-level override via request.state.resource_ctx
        resource_ctx = getattr(request.state, "resource_ctx", None) or ctx
        ok = await authorize(db, current.actor, permission, resource_ctx)
        if not ok:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
        return current

    _dep.__permission__ = permission  # type: ignore[attr-defined]
    return _dep


# Marker for public routes (used by route-permission tests)
def public_route(fn: Callable) -> Callable:
    fn.__permission__ = "public"  # type: ignore[attr-defined]
    return fn
