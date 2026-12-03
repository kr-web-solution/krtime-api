from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import Office, OfficeKiosk
from app.modules.kiosks import service as kiosks_service
from app.modules.kiosks.schemas import (
    HeartbeatIn,
    HeartbeatOut,
    KioskCreate,
    KioskCreateOut,
    KioskOut,
    KioskProvisionIn,
    KioskProvisionOut,
    OfficeQrOut,
)
from app.modules.rbac.service import assert_office_access, office_filter_for_permission

router = APIRouter(prefix="/api/v1/kiosks", tags=["kiosks"])


def _out(k: OfficeKiosk) -> KioskOut:
    return KioskOut(
        id=str(k.id),
        office_id=str(k.office_id),
        organization_id=str(k.organization_id),
        name=k.name,
        status=k.status,
        ble_capable=k.ble_capable,
        ble_service_uuid=k.ble_service_uuid,
        last_heartbeat_at=k.last_heartbeat_at.isoformat() if k.last_heartbeat_at else None,
        battery_pct=k.battery_pct,
        charging=k.charging,
        app_version=k.app_version,
        online_status=kiosks_service.kiosk_online_status(k),
        secret_version=k.secret_version,
    )


async def _kiosk_from_headers(
    db: AsyncSession,
    *,
    x_kiosk_id: str | None,
    x_kiosk_secret: str | None,
) -> OfficeKiosk:
    if not x_kiosk_id or not x_kiosk_secret:
        raise HTTPException(status_code=401, detail="Kiosk credentials required")
    kiosk = await db.get(OfficeKiosk, UUID(x_kiosk_id))
    if kiosk is None or not kiosks_service.verify_kiosk_secret(kiosk, x_kiosk_secret):
        raise HTTPException(status_code=401, detail="Invalid kiosk credentials")
    return kiosk


@router.get("", response_model=list[KioskOut])
async def list_kiosks(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("kiosks.manage"))],
    office_id: str | None = None,
) -> list[KioskOut]:
    q = select(OfficeKiosk).where(
        OfficeKiosk.organization_id == current.actor.organization_id
    )
    allowed = await office_filter_for_permission(db, current.actor, "kiosks.manage")
    if office_id:
        oid = UUID(office_id)
        await assert_office_access(db, current.actor, "kiosks.manage", oid)
        q = q.where(OfficeKiosk.office_id == oid)
    elif allowed is not None:
        if not allowed:
            return []
        q = q.where(OfficeKiosk.office_id.in_(allowed))
    rows = (await db.scalars(q.order_by(OfficeKiosk.name))).all()
    return [_out(k) for k in rows]


@router.post("", response_model=KioskCreateOut, status_code=status.HTTP_201_CREATED)
async def create_kiosk(
    payload: KioskCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("kiosks.manage"))],
) -> KioskCreateOut:
    office = await db.get(Office, UUID(payload.office_id))
    if office is None or office.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Office not found")
    await assert_office_access(db, current.actor, "kiosks.manage", office.id)
    kiosk, code = await kiosks_service.create_kiosk(
        db, office=office, name=payload.name, actor_user_id=current.user.id
    )
    return KioskCreateOut(
        id=str(kiosk.id),
        office_id=str(kiosk.office_id),
        name=kiosk.name,
        status=kiosk.status,
        provisioning_code=code,
    )


@router.post("/provision", response_model=KioskProvisionOut)
async def provision_kiosk(
    payload: KioskProvisionIn,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> KioskProvisionOut:
    kiosk, secret = await kiosks_service.provision_kiosk(
        db,
        code=payload.code,
        ble_capable=payload.ble_capable,
        app_version=payload.app_version,
    )
    return KioskProvisionOut(
        kiosk_id=str(kiosk.id),
        kiosk_secret=secret,
        ble_service_uuid=kiosk.ble_service_uuid,
        name=kiosk.name,
        office_id=str(kiosk.office_id),
    )


provision_kiosk.__permission__ = "public"  # type: ignore[attr-defined]


@router.post("/heartbeat", response_model=HeartbeatOut)
async def heartbeat(
    payload: HeartbeatIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    x_kiosk_id: Annotated[str | None, Header(alias="X-Kiosk-Id")] = None,
    x_kiosk_secret: Annotated[str | None, Header(alias="X-Kiosk-Secret")] = None,
) -> HeartbeatOut:
    kiosk = await _kiosk_from_headers(db, x_kiosk_id=x_kiosk_id, x_kiosk_secret=x_kiosk_secret)
    data = await kiosks_service.heartbeat(
        db,
        kiosk=kiosk,
        battery_pct=payload.battery_pct,
        charging=payload.charging,
        ble_state=payload.ble_state,
        app_version=payload.app_version,
        local_time_ms=payload.local_time_ms,
    )
    return HeartbeatOut(**data)


heartbeat.__permission__ = "public"  # type: ignore[attr-defined]


@router.get("/qr")
async def current_qr(
    db: Annotated[AsyncSession, Depends(get_db)],
    x_kiosk_id: Annotated[str | None, Header(alias="X-Kiosk-Id")] = None,
    x_kiosk_secret: Annotated[str | None, Header(alias="X-Kiosk-Secret")] = None,
) -> dict:
    kiosk = await _kiosk_from_headers(db, x_kiosk_id=x_kiosk_id, x_kiosk_secret=x_kiosk_secret)
    return await kiosks_service.current_qr_payload(db, kiosk)


current_qr.__permission__ = "public"  # type: ignore[attr-defined]


@router.get("/office/{office_id}/qr", response_model=OfficeQrOut)
async def office_display_qr(
    office_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("kiosks.manage"))],
) -> OfficeQrOut:
    """Admin-session office QR — no tablet provision / kiosk secret in the browser."""
    office = await db.get(Office, office_id)
    if office is None or office.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Office not found")
    await assert_office_access(db, current.actor, "kiosks.manage", office.id)
    kiosk = await kiosks_service.ensure_office_display_kiosk(
        db, office=office, actor_user_id=current.user.id
    )
    data = await kiosks_service.current_qr_payload(db, kiosk)
    return OfficeQrOut(
        office_id=str(office.id),
        office_name=data.get("office_name"),
        kiosk_id=str(kiosk.id),
        qr_payload=data["qr_payload"],
        window=data["window"],
        serial=data["serial"],
        window_seconds=data["window_seconds"],
        seconds_remaining=data["seconds_remaining"],
        server_time_ms=data["server_time_ms"],
    )


@router.post("/{kiosk_id}/rotate-secret")
async def rotate_secret(
    kiosk_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("kiosks.manage"))],
) -> dict[str, str | int]:
    kiosk = await db.get(OfficeKiosk, kiosk_id)
    if kiosk is None or kiosk.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await assert_office_access(db, current.actor, "kiosks.manage", kiosk.office_id)
    secret = await kiosks_service.rotate_secret(
        db, kiosk=kiosk, actor_user_id=current.user.id
    )
    return {
        "kiosk_id": str(kiosk.id),
        "kiosk_secret": secret,
        "secret_version": kiosk.secret_version,
    }


@router.post("/{kiosk_id}/revoke")
async def revoke_kiosk(
    kiosk_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("kiosks.manage"))],
) -> dict:
    kiosk = await db.get(OfficeKiosk, kiosk_id)
    if kiosk is None or kiosk.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await assert_office_access(db, current.actor, "kiosks.manage", kiosk.office_id)
    await kiosks_service.revoke_kiosk(db, kiosk=kiosk, actor_user_id=current.user.id)
    return {"message": "Kiosk revoked"}


@router.delete("/{kiosk_id}")
async def delete_kiosk(
    kiosk_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("kiosks.manage"))],
) -> dict:
    kiosk = await db.get(OfficeKiosk, kiosk_id)
    if kiosk is None or kiosk.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await assert_office_access(db, current.actor, "kiosks.manage", kiosk.office_id)
    await kiosks_service.delete_kiosk(db, kiosk=kiosk, actor_user_id=current.user.id)
    return {"message": "Kiosk deleted"}


@router.delete("")
async def delete_all_kiosks(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("kiosks.manage"))],
    office_id: str | None = None,
) -> dict:
    allowed = await office_filter_for_permission(db, current.actor, "kiosks.manage")
    office_ids: set[UUID] | None
    if office_id:
        oid = UUID(office_id)
        await assert_office_access(db, current.actor, "kiosks.manage", oid)
        office_ids = {oid}
    else:
        office_ids = allowed
    count = await kiosks_service.delete_all_kiosks(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        office_ids=office_ids,
    )
    return {"message": "Kiosks deleted", "deleted": count}
