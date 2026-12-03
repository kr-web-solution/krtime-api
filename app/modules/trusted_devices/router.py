from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import DeviceChangeRequest, User
from app.modules.rbac.service import is_super_admin, office_filter_for_permission
from app.modules.trusted_devices import service as td_service

router = APIRouter(prefix="/api/v1/trusted-devices", tags=["trusted-devices"])


class CheckIn(BaseModel):
    channel: str = Field(pattern="^(WEB|APP)$")
    device_secret: str | None = None
    public_key: str | None = None
    employee_device_id: str | None = None
    label: str | None = None


class ChangeRequestIn(BaseModel):
    channel: str = Field(pattern="^(WEB|APP)$")
    device_secret: str | None = None
    public_key: str | None = None
    employee_device_id: str | None = None
    label: str | None = None


class ReviewIn(BaseModel):
    approve: bool
    note: str | None = None


class RequestOut(BaseModel):
    id: str
    user_id: str
    channel: str
    status: str
    old_label: str | None
    new_label: str | None
    new_user_agent: str | None
    new_ip: str | None
    device_secret: str | None = None
    user_email: str | None = None
    user_name: str | None = None


def _req_out(
    r: DeviceChangeRequest,
    *,
    device_secret: str | None = None,
    user_email: str | None = None,
    user_name: str | None = None,
) -> RequestOut:
    return RequestOut(
        id=str(r.id),
        user_id=str(r.user_id),
        channel=r.channel,
        status=r.status,
        old_label=r.old_label,
        new_label=r.new_label,
        new_user_agent=r.new_user_agent,
        new_ip=r.new_ip,
        device_secret=device_secret,
        user_email=user_email,
        user_name=user_name,
    )


@router.post("/check")
async def check_device(
    payload: CheckIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict:
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    if payload.channel == "WEB":
        return await td_service.check_web_device(
            db,
            user=current.user,
            secret=payload.device_secret,
            label=payload.label,
            user_agent=ua,
            ip=ip,
        )
    return await td_service.check_app_device(
        db,
        user=current.user,
        employee_device_id=UUID(payload.employee_device_id) if payload.employee_device_id else None,
        public_key=payload.public_key,
    )


check_device.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/request-change", response_model=RequestOut, status_code=201)
async def request_change(
    payload: ChangeRequestIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> RequestOut:
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    secret = payload.device_secret
    if payload.channel == "WEB" and not secret:
        secret = td_service.new_workstation_secret()
    req = await td_service.request_change(
        db,
        user=current.user,
        channel=payload.channel,
        secret=secret,
        public_key=payload.public_key,
        employee_device_id=UUID(payload.employee_device_id) if payload.employee_device_id else None,
        label=payload.label,
        user_agent=ua,
        ip=ip,
    )
    return _req_out(req, device_secret=secret if payload.channel == "WEB" else None)


request_change.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/change-requests", response_model=list[RequestOut])
async def list_change_requests(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("devices.approve"))],
) -> list[RequestOut]:
    super_admin = await is_super_admin(db, current.actor)
    if super_admin:
        rows = await td_service.list_pending(
            db,
            organization_id=current.actor.organization_id,
            for_manager=False,
            office_ids=None,
        )
    else:
        allowed = await office_filter_for_permission(db, current.actor, "devices.approve")
        if allowed is not None and not allowed:
            return []
        rows = await td_service.list_pending(
            db,
            organization_id=current.actor.organization_id,
            for_manager=True,
            office_ids=allowed,
        )
    out: list[RequestOut] = []
    for r in rows:
        user = await db.get(User, r.user_id)
        out.append(
            _req_out(
                r,
                user_email=user.email if user else None,
                user_name=user.full_name if user else None,
            )
        )
    return out


@router.get("")
async def list_trusted(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("devices.view"))],
) -> list[dict]:
    return await td_service.list_trusted_devices(
        db, organization_id=current.actor.organization_id
    )


@router.delete("/{device_id}")
async def revoke_trusted(
    device_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("devices.revoke"))],
    channel: str = "WEB",
) -> dict:
    if channel not in {"WEB", "APP"}:
        raise HTTPException(status_code=400, detail="channel must be WEB or APP")
    await td_service.revoke_trusted_device(
        db,
        organization_id=current.actor.organization_id,
        device_id=device_id,
        channel=channel,
        actor_user_id=current.user.id,
    )
    return {"message": "Device revoked"}


@router.post("/change-requests/{request_id}/review", response_model=RequestOut)
async def review_change_request(
    request_id: UUID,
    payload: ReviewIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("devices.approve"))],
) -> RequestOut:
    req = await db.get(DeviceChangeRequest, request_id)
    if req is None or req.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    super_admin = await is_super_admin(db, current.actor)
    is_mgr_target = await td_service.is_office_manager(db, req.user_id)
    if is_mgr_target or req.channel == "WEB":
        if not super_admin:
            raise HTTPException(status_code=403, detail="Only Super Admin can review this request")
    reviewed = await td_service.review_request(
        db,
        req=req,
        actor_user_id=current.user.id,
        approve=payload.approve,
        note=payload.note,
    )
    return _req_out(reviewed)
