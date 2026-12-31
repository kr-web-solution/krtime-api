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
    SignupDraftIn,
    SignupDraftOut,
    SignupIn,
    SignupOut,
    TokenOut,
)
from app.modules.auth import signup as signup_service
from app.modules.auth import signup_draft as draft_service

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
        key=settings.access_cookie_name,
        value=access,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,  # type: ignore[arg-type]
        max_age=settings.jwt_access_token_minutes * 60,
        path="/",
    )


@router.post("/signup", response_model=SignupOut)
@public_route
async def signup(
    payload: SignupIn,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SignupOut:
    if not payload.accept_terms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You must accept the terms to create an account",
        )
    result = await signup_service.signup_owner(
        db,
        payload=payload.model_dump(),
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    if payload.signup_session_token:
        await draft_service.delete_draft(db, session_token=payload.signup_session_token)
    _set_refresh_cookie(response, result["refresh_token"], settings)
    _set_access_cookie(response, result["access_token"], settings)
    return SignupOut(
        access_token=result["access_token"],
        expires_in=settings.jwt_access_token_minutes * 60,
        must_change_password=False,
        refresh_token=result["refresh_token"],
        organization=result["organization"],
        office=result["office"],
        user=result["user"],
    )


@router.put("/signup-draft", response_model=SignupDraftOut)
@public_route
async def save_signup_draft(
    payload: SignupDraftIn,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SignupDraftOut:
    """Save current wizard step so refresh resumes correctly."""
    data = await draft_service.upsert_draft(
        db,
        session_token=payload.session_token,
        step=payload.step,
        payload=payload.payload,
    )
    return SignupDraftOut(**data)


@router.get("/signup-draft/{session_token}", response_model=SignupDraftOut)
@public_route
async def load_signup_draft(
    session_token: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SignupDraftOut:
    data = await draft_service.require_draft(db, session_token=session_token)
    return SignupDraftOut(**data)


@router.delete("/signup-draft/{session_token}", response_model=MessageOut)
@public_route
async def clear_signup_draft(
    session_token: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MessageOut:
    await draft_service.delete_draft(db, session_token=session_token)
    return MessageOut(message="Draft cleared")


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
        email=payload.email,
        phone=payload.phone,
        identifier=payload.identifier,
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
            request, db, credentials, request.cookies.get(settings.access_cookie_name)
        )
        user = current.user
    except HTTPException:
        user = None
    raw = request.cookies.get(settings.refresh_cookie_name)
    if not raw and body is not None:
        raw = body.refresh_token
    await auth_service.logout(db, raw_refresh=raw, user=user)
    response.delete_cookie(settings.refresh_cookie_name, path="/api/v1/auth")
    response.delete_cookie(settings.access_cookie_name, path="/")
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
