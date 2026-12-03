"""Kiosk create, provision, heartbeat, QR generation."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto_attendance import (
    build_qr_payload,
    decrypt_secret,
    encrypt_secret,
    new_kiosk_secret,
    qr_hmac_code,
    qr_window,
)
from app.core.security import hash_token
from app.models import KioskProvisioningCode, Office, OfficeKiosk
from app.modules.audit.service import write_audit


async def create_kiosk(
    db: AsyncSession,
    *,
    office: Office,
    name: str,
    actor_user_id: UUID,
) -> tuple[OfficeKiosk, str]:
    kiosk = OfficeKiosk(
        office_id=office.id,
        organization_id=office.organization_id,
        name=name,
        status="PENDING",
        ble_service_uuid=str(uuid.uuid4()),
    )
    db.add(kiosk)
    await db.flush()
    raw = secrets.token_urlsafe(10).upper()[:12]
    db.add(
        KioskProvisioningCode(
            kiosk_id=kiosk.id,
            code_hash=hash_token(raw),
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            created_by=actor_user_id,
        )
    )
    await write_audit(
        db,
        organization_id=office.organization_id,
        actor_user_id=actor_user_id,
        action="kiosks.create",
        entity_type="office_kiosk",
        entity_id=str(kiosk.id),
        after={"name": name},
    )
    await db.commit()
    await db.refresh(kiosk)
    return kiosk, raw


async def provision_kiosk(
    db: AsyncSession,
    *,
    code: str,
    ble_capable: bool,
    app_version: str | None,
) -> tuple[OfficeKiosk, str]:
    row = await db.scalar(
        select(KioskProvisioningCode).where(
            KioskProvisioningCode.code_hash == hash_token(code),
            KioskProvisioningCode.used_at.is_(None),
        )
    )
    if row is None or row.expires_at < datetime.now(UTC):
        raise HTTPException(status_code=400, detail="Invalid or expired provisioning code")
    kiosk = await db.get(OfficeKiosk, row.kiosk_id)
    if kiosk is None or kiosk.revoked_at is not None:
        raise HTTPException(status_code=400, detail="Kiosk unavailable")
    secret = new_kiosk_secret()
    kiosk.secret_enc = encrypt_secret(secret)
    kiosk.secret_version = (kiosk.secret_version or 0) + 1
    kiosk.ble_capable = ble_capable
    kiosk.status = "ACTIVE"
    kiosk.app_version = app_version
    row.used_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(kiosk)
    return kiosk, secret.hex()


async def heartbeat(
    db: AsyncSession,
    *,
    kiosk: OfficeKiosk,
    battery_pct: float | None,
    charging: bool | None,
    ble_state: bool | None,
    app_version: str | None,
    local_time_ms: int | None,
) -> dict:
    now = datetime.now(UTC)
    kiosk.last_heartbeat_at = now
    kiosk.battery_pct = battery_pct
    kiosk.charging = charging
    if ble_state is not None:
        kiosk.ble_capable = bool(ble_state) or kiosk.ble_capable
    if app_version:
        kiosk.app_version = app_version
    server_ms = int(now.timestamp() * 1000)
    if local_time_ms is not None:
        kiosk.time_offset_ms = server_ms - local_time_ms
    await db.commit()
    office = await db.get(Office, kiosk.office_id)
    policy = (office.policy if office else {}) or {}
    w = int(policy.get("qr_window_seconds", 15))
    return {
        "server_time_ms": server_ms,
        "qr_window_seconds": w,
        "status": kiosk_online_status(kiosk),
    }


def kiosk_online_status(kiosk: OfficeKiosk) -> str:
    if kiosk.revoked_at or kiosk.status != "ACTIVE":
        return "OFFLINE"
    if kiosk.last_heartbeat_at is None:
        return "OFFLINE"
    age = (datetime.now(UTC) - kiosk.last_heartbeat_at).total_seconds()
    if age <= 90:
        return "ONLINE"
    if age <= 300:
        return "DEGRADED"
    return "OFFLINE"


async def rotate_secret(
    db: AsyncSession,
    *,
    kiosk: OfficeKiosk,
    actor_user_id: UUID,
) -> str:
    secret = new_kiosk_secret()
    kiosk.secret_enc = encrypt_secret(secret)
    kiosk.secret_version = (kiosk.secret_version or 0) + 1
    await write_audit(
        db,
        organization_id=kiosk.organization_id,
        actor_user_id=actor_user_id,
        action="kiosks.rotate_secret",
        entity_type="office_kiosk",
        entity_id=str(kiosk.id),
        after={"secret_version": kiosk.secret_version},
    )
    await db.commit()
    return secret.hex()


async def revoke_kiosk(
    db: AsyncSession,
    *,
    kiosk: OfficeKiosk,
    actor_user_id: UUID,
) -> None:
    kiosk.status = "REVOKED"
    kiosk.revoked_at = datetime.now(UTC)
    await write_audit(
        db,
        organization_id=kiosk.organization_id,
        actor_user_id=actor_user_id,
        action="kiosks.revoke",
        entity_type="office_kiosk",
        entity_id=str(kiosk.id),
    )
    await db.commit()


async def delete_kiosk(
    db: AsyncSession,
    *,
    kiosk: OfficeKiosk,
    actor_user_id: UUID,
) -> None:
    org_id = kiosk.organization_id
    kid = str(kiosk.id)
    await write_audit(
        db,
        organization_id=org_id,
        actor_user_id=actor_user_id,
        action="kiosks.delete",
        entity_type="office_kiosk",
        entity_id=kid,
        after={"name": kiosk.name, "status": kiosk.status},
    )
    await db.delete(kiosk)
    await db.commit()


async def delete_all_kiosks(
    db: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    office_ids: set[UUID] | None,
) -> int:
    q = select(OfficeKiosk).where(OfficeKiosk.organization_id == organization_id)
    if office_ids is not None:
        if not office_ids:
            return 0
        q = q.where(OfficeKiosk.office_id.in_(office_ids))
    rows = list((await db.scalars(q)).all())
    for kiosk in rows:
        await write_audit(
            db,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action="kiosks.delete",
            entity_type="office_kiosk",
            entity_id=str(kiosk.id),
            after={"name": kiosk.name, "status": kiosk.status, "bulk": True},
        )
        await db.delete(kiosk)
    await db.commit()
    return len(rows)


def verify_kiosk_secret(kiosk: OfficeKiosk, secret_hex: str) -> bool:
    if not kiosk.secret_enc or kiosk.status != "ACTIVE" or kiosk.revoked_at:
        return False
    try:
        expected = decrypt_secret(kiosk.secret_enc)
        got = bytes.fromhex(secret_hex)
    except Exception:  # noqa: BLE001
        return False
    import hmac as hm

    return hm.compare_digest(expected, got)


async def _qr_serial(kiosk_id: UUID) -> int:
    try:
        from app.core.valkey import get_valkey

        raw = await get_valkey().get(f"kiosk:qr_serial:{kiosk_id}")
        return int(raw or 0)
    except Exception:  # noqa: BLE001
        return 0


async def bump_qr_serial(kiosk_id: UUID) -> int:
    """Invalidate current QR immediately after a successful employee scan."""
    try:
        from app.core.valkey import get_valkey

        return int(await get_valkey().incr(f"kiosk:qr_serial:{kiosk_id}"))
    except Exception:  # noqa: BLE001
        return 0


OFFICE_QR_WINDOW_SECONDS = 10


async def ensure_office_display_kiosk(
    db: AsyncSession,
    *,
    office: Office,
    actor_user_id: UUID,
) -> OfficeKiosk:
    """One virtual display kiosk per office — always ACTIVE with a secret (no tablet provision)."""
    policy = dict(office.policy or {})
    if int(policy.get("qr_window_seconds", OFFICE_QR_WINDOW_SECONDS)) != OFFICE_QR_WINDOW_SECONDS:
        policy["qr_window_seconds"] = OFFICE_QR_WINDOW_SECONDS
        office.policy = policy

    row = await db.scalar(
        select(OfficeKiosk)
        .where(
            OfficeKiosk.office_id == office.id,
            OfficeKiosk.revoked_at.is_(None),
            OfficeKiosk.status != "REVOKED",
        )
        .order_by(OfficeKiosk.created_at.asc())
        .limit(1)
    )
    if row is None:
        secret = new_kiosk_secret()
        row = OfficeKiosk(
            office_id=office.id,
            organization_id=office.organization_id,
            name=f"{office.name} QR",
            status="ACTIVE",
            ble_capable=False,
            ble_service_uuid=str(uuid.uuid4()),
            secret_enc=encrypt_secret(secret),
            secret_version=1,
            app_version="office-display-1.0",
            last_heartbeat_at=datetime.now(UTC),
        )
        db.add(row)
        await db.flush()
        await write_audit(
            db,
            organization_id=office.organization_id,
            actor_user_id=actor_user_id,
            action="kiosks.ensure_office_display",
            entity_type="office_kiosk",
            entity_id=str(row.id),
            after={"office_id": str(office.id), "name": row.name},
        )
        await db.commit()
        await db.refresh(row)
        return row

    changed = False
    if not row.secret_enc or row.status != "ACTIVE":
        secret = new_kiosk_secret()
        row.secret_enc = encrypt_secret(secret)
        row.secret_version = (row.secret_version or 0) + 1
        row.status = "ACTIVE"
        row.revoked_at = None
        changed = True
    row.last_heartbeat_at = datetime.now(UTC)
    row.app_version = row.app_version or "office-display-1.0"
    if changed:
        await write_audit(
            db,
            organization_id=office.organization_id,
            actor_user_id=actor_user_id,
            action="kiosks.ensure_office_display",
            entity_type="office_kiosk",
            entity_id=str(row.id),
            after={"reactivated": True},
        )
    await db.commit()
    await db.refresh(row)
    return row


async def current_qr_payload(db: AsyncSession, kiosk: OfficeKiosk) -> dict:
    if not kiosk.secret_enc or kiosk.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Kiosk not provisioned")
    office = await db.get(Office, kiosk.office_id)
    policy = (office.policy if office else {}) or {}
    w = int(policy.get("qr_window_seconds", OFFICE_QR_WINDOW_SECONDS))
    w = max(10, min(15, w))
    now_s = int(datetime.now(UTC).timestamp())
    window = qr_window(now_s, w)
    serial = await _qr_serial(kiosk.id)
    secret = decrypt_secret(kiosk.secret_enc)
    code = qr_hmac_code(secret, kiosk.id, window, serial=serial)
    payload = build_qr_payload(kiosk.id, window, code, serial=serial)
    remaining = w - (now_s % w)
    if remaining == 0:
        remaining = w
    return {
        "qr_payload": payload,
        "window": window,
        "serial": serial,
        "window_seconds": w,
        "seconds_remaining": remaining,
        "server_time_ms": now_s * 1000,
        "office_name": office.name if office else None,
    }
