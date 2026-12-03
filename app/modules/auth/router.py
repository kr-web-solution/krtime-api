"""Auth routes — public login/refresh; authenticated me/password/logout."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.deps import CurrentUser, bearer, get_current_user, public_route
from app.modules.auth import service as auth_service
from app.modules.auth.schemas import (
    ChangePasswordIn,
    LoginIn,
    MeOut,
    MessageOut,
    RefreshIn,
    TokenOut,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _set_refresh_cookie(response: Response, raw: str, settings: Settings) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=raw,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,  # type: ignore[arg-type]
        max_age=settings.refresh_token_days * 86400,
        path="/api/v1/auth",
    )


def _set_access_cookie(response: Response, access: str, settings: Settings) -> None:
    response.set_cookie(
        key="krtime_access",
        value=access,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,  # type: ignore[arg-type]
        max_age=settings.jwt_access_token_minutes * 60,
        path="/",
    )


@router.post("/login", response_model=TokenOut)
@public_route
async def login(
    payload: LoginIn,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenOut:
    access, refresh, user, _sid = await auth_service.login(
        db,
        email=str(payload.email),
        password=payload.password,
        settings=settings,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    _set_refresh_cookie(response, refresh, settings)
    _set_access_cookie(response, access, settings)
    return TokenOut(
        access_token=access,
        expires_in=settings.jwt_access_token_minutes * 60,
        must_change_password=user.must_change_password,
        refresh_token=refresh,
    )


@router.post("/refresh", response_model=TokenOut)
@public_route
async def refresh(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    payload: RefreshIn = RefreshIn(),
) -> TokenOut:
    raw = request.cookies.get(settings.refresh_cookie_name) or payload.refresh_token
    if not raw:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing refresh")
    access, refresh_raw, user, _sid = await auth_service.refresh(
        db,
        raw_refresh=raw,
        settings=settings,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    _set_refresh_cookie(response, refresh_raw, settings)
    _set_access_cookie(response, access, settings)
    return TokenOut(
        access_token=access,
        expires_in=settings.jwt_access_token_minutes * 60,
        must_change_password=user.must_change_password,
        refresh_token=refresh_raw,
    )


@router.post("/logout", response_model=MessageOut)
@public_route
async def logout(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)] = None,
    body: RefreshIn | None = None,
) -> MessageOut:
    user = None
    try:
        current = await get_current_user(
            request, db, credentials, request.cookies.get("krtime_access")
        )
        user = current.user
    except HTTPException:
        user = None
    raw = request.cookies.get(settings.refresh_cookie_name)
    if not raw and body is not None:
        raw = body.refresh_token
    await auth_service.logout(db, raw_refresh=raw, user=user)
    response.delete_cookie(settings.refresh_cookie_name, path="/api/v1/auth")
    response.delete_cookie("krtime_access", path="/")
    return MessageOut(message="Logged out")


@router.get("/me", response_model=MeOut)
async def me(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> MeOut:
    data = await auth_service.me_payload(db, current.user)
    return MeOut(**data)


me.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/change-password", response_model=TokenOut)
async def change_password(
    payload: ChangePasswordIn,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> TokenOut:
    settings = get_settings()
    access, refresh, user, _sid = await auth_service.change_password(
        db,
        user=current.user,
        current_password=payload.current_password,
        new_password=payload.new_password,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    _set_refresh_cookie(response, refresh, settings)
    _set_access_cookie(response, access, settings)
    return TokenOut(
        access_token=access,
        expires_in=settings.jwt_access_token_minutes * 60,
        must_change_password=False,
        refresh_token=refresh,
    )


change_password.__permission__ = "authenticated"  # type: ignore[attr-defined]
