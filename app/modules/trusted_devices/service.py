"""One account = one trusted device (WEB workstation + APP phone change requests)."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_token
from app.models import (
    DeviceChangeRequest,
    Employee,
    EmployeeDevice,
    Office,
    Role,
    User,
    UserRole,
    UserWorkstation,
)
from app.modules.audit.service import write_audit
from app.modules.rbac.service import invalidate_user_perms


def new_workstation_secret() -> str:
    return secrets.token_urlsafe(32)


async def is_office_manager(db: AsyncSession, user_id: UUID) -> bool:
    today = datetime.now(UTC).date()
    row = await db.scalar(
        select(Role.id)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(
            UserRole.user_id == user_id,
            Role.name.in_(["Office Manager", "Office Admin"]),
            Role.is_active.is_(True),
            UserRole.effective_from <= today,
            (UserRole.effective_to.is_(None)) | (UserRole.effective_to >= today),
        )
        .limit(1)
    )
    return row is not None


async def check_web_device(
    db: AsyncSession,
    *,
    user: User,
    secret: str | None,
    label: str | None,
    user_agent: str | None,
    ip: str | None,
) -> dict:
    trusted = await db.scalar(
        select(UserWorkstation).where(
            UserWorkstation.user_id == user.id,
            UserWorkstation.status == "TRUSTED",
        )
    )
    pending = await db.scalar(
        select(DeviceChangeRequest).where(
            DeviceChangeRequest.user_id == user.id,
            DeviceChangeRequest.channel == "WEB",
            DeviceChangeRequest.status == "PENDING",
        )
    )
    if trusted is None:
        # First bind
        raw = secret or new_workstation_secret()
        ws = UserWorkstation(
            user_id=user.id,
            organization_id=user.organization_id,
            secret_hash=hash_token(raw),
            label=label or "Browser workstation",
            user_agent=user_agent,
            last_ip=ip,
            status="TRUSTED",
            last_seen_at=datetime.now(UTC),
            approved_by=user.id,
        )
        db.add(ws)
        await db.commit()
        return {
            "status": "TRUSTED",
            "channel": "WEB",
            "device_secret": raw,
            "label": ws.label,
            "message": "This device is now your trusted workstation.",
        }

    if secret and hash_token(secret) == trusted.secret_hash:
        trusted.last_seen_at = datetime.now(UTC)
        trusted.last_ip = ip
        if user_agent:
            trusted.user_agent = user_agent
        await db.commit()
        return {
            "status": "TRUSTED",
            "channel": "WEB",
            "label": trusted.label,
            "message": "Trusted device OK",
        }

    return {
        "status": "WRONG_DEVICE",
        "channel": "WEB",
        "trusted_label": trusted.label,
        "pending_request_id": str(pending.id) if pending else None,
        "message": "This is not your trusted device.",
    }


async def check_app_device(
    db: AsyncSession,
    *,
    user: User,
    employee_device_id: UUID | None,
    public_key: str | None,
) -> dict:
    emp = await db.scalar(select(Employee).where(Employee.user_id == user.id))
    if emp is None:
        return {
            "status": "NO_EMPLOYEE",
            "channel": "APP",
            "message": "No employee profile linked",
        }
    trusted = await db.scalar(
        select(EmployeeDevice).where(
            EmployeeDevice.employee_id == emp.id,
            EmployeeDevice.status == "ACTIVE",
        )
    )
    pending = await db.scalar(
        select(DeviceChangeRequest).where(
            DeviceChangeRequest.user_id == user.id,
            DeviceChangeRequest.channel == "APP",
            DeviceChangeRequest.status == "PENDING",
        )
    )
    if trusted is None:
        return {
            "status": "UNBOUND",
            "channel": "APP",
            "message": "No trusted phone yet — enroll a device.",
            "pending_request_id": str(pending.id) if pending else None,
        }

    match = False
    if employee_device_id and trusted.id == employee_device_id:
        match = True
    if public_key and trusted.public_key == public_key:
        match = True
    if match:
        trusted.last_seen_at = datetime.now(UTC)
        await db.commit()
        return {
            "status": "TRUSTED",
            "channel": "APP",
            "label": trusted.device_model or "Phone",
            "device_id": str(trusted.id),
            "message": "Trusted device OK",
        }

    return {
        "status": "WRONG_DEVICE",
        "channel": "APP",
        "trusted_label": trusted.device_model or "Phone",
        "pending_request_id": str(pending.id) if pending else None,
        "message": "This is not your trusted device.",
    }


async def request_change(
    db: AsyncSession,
    *,
    user: User,
    channel: str,
    secret: str | None,
    public_key: str | None,
    employee_device_id: UUID | None,
    label: str | None,
    user_agent: str | None,
    ip: str | None,
) -> DeviceChangeRequest:
    channel = channel.upper()
    if channel not in {"WEB", "APP"}:
        raise HTTPException(status_code=400, detail="channel must be WEB or APP")

    existing = await db.scalar(
        select(DeviceChangeRequest).where(
            DeviceChangeRequest.user_id == user.id,
            DeviceChangeRequest.channel == channel,
            DeviceChangeRequest.status == "PENDING",
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="A change request is already pending")

    old_id = None
    old_label = None
    new_secret_hash = None
    new_device_id = None

    if channel == "WEB":
        trusted = await db.scalar(
            select(UserWorkstation).where(
                UserWorkstation.user_id == user.id,
                UserWorkstation.status == "TRUSTED",
            )
        )
        if trusted is None:
            raise HTTPException(status_code=400, detail="No trusted workstation to change")
        if not secret:
            raise HTTPException(status_code=400, detail="device_secret required")
        if hash_token(secret) == trusted.secret_hash:
            raise HTTPException(status_code=400, detail="Already on the trusted device")
        old_id = trusted.id
        old_label = trusted.label
        new_secret_hash = hash_token(secret)
    else:
        emp = await db.scalar(select(Employee).where(Employee.user_id == user.id))
        if emp is None:
            raise HTTPException(status_code=400, detail="No employee profile linked")
        trusted = await db.scalar(
            select(EmployeeDevice).where(
                EmployeeDevice.employee_id == emp.id,
                EmployeeDevice.status == "ACTIVE",
            )
        )
        if trusted is None:
            # First phone bind — PENDING unless office.policy.auto_approve_devices.
            if not public_key:
                raise HTTPException(status_code=400, detail="public_key required for first bind")
            old_id = None
            old_label = None
            auto_approve = False
            if emp.primary_office_id:
                office = await db.get(Office, emp.primary_office_id)
                if office and (office.policy or {}).get("auto_approve_devices"):
                    auto_approve = True
            new_dev = EmployeeDevice(
                employee_id=emp.id,
                public_key=public_key,
                key_alg="ES256",
                device_model=label or "Phone",
                status="ACTIVE" if auto_approve else "PENDING",
                registered_at=datetime.now(UTC),
                approved_by=user.id if auto_approve else None,
            )
            db.add(new_dev)
            await db.flush()
            new_device_id = new_dev.id
            if auto_approve:
                # No admin queue — treat as already trusted for QR-only / lab testing.
                await write_audit(
                    db,
                    organization_id=user.organization_id,
                    actor_user_id=user.id,
                    action="devices.auto_approve",
                    entity_type="employee_device",
                    entity_id=str(new_dev.id),
                    after={"label": new_dev.device_model, "reason": "auto_approve_devices"},
                )
                await db.commit()
                await db.refresh(new_dev)
                # Synthetic approved request so callers still get a RequestOut-compatible row.
                req = DeviceChangeRequest(
                    user_id=user.id,
                    organization_id=user.organization_id,
                    channel=channel,
                    status="APPROVED",
                    old_device_id=None,
                    old_label=None,
                    new_public_key=public_key,
                    new_employee_device_id=new_dev.id,
                    new_label=label or "Phone",
                    new_user_agent=user_agent,
                    new_ip=ip,
                    reviewed_by=user.id,
                    reviewed_at=datetime.now(UTC),
                    review_note="auto_approve_devices",
                )
                db.add(req)
                await db.commit()
                await db.refresh(req)
                return req
        else:
            old_id = trusted.id
            old_label = trusted.device_model
            if employee_device_id:
                new_dev = await db.get(EmployeeDevice, employee_device_id)
                if new_dev is None or new_dev.employee_id != emp.id:
                    raise HTTPException(status_code=400, detail="Invalid new device")
                new_device_id = new_dev.id
                public_key = new_dev.public_key
                label = label or new_dev.device_model
            elif public_key:
                # Create PENDING employee device for the new phone
                new_dev = EmployeeDevice(
                    employee_id=emp.id,
                    public_key=public_key,
                    key_alg="ES256",
                    device_model=label,
                    status="PENDING",
                    registered_at=datetime.now(UTC),
                )
                db.add(new_dev)
                await db.flush()
                new_device_id = new_dev.id
            else:
                raise HTTPException(status_code=400, detail="public_key or employee_device_id required")

    req = DeviceChangeRequest(
        user_id=user.id,
        organization_id=user.organization_id,
        channel=channel,
        status="PENDING",
        old_device_id=old_id,
        old_label=old_label,
        new_secret_hash=new_secret_hash,
        new_public_key=public_key,
        new_employee_device_id=new_device_id,
        new_label=label,
        new_user_agent=user_agent,
        new_ip=ip,
    )
    db.add(req)
    await write_audit(
        db,
        organization_id=user.organization_id,
        actor_user_id=user.id,
        action="devices.change_request",
        entity_type="device_change_request",
        entity_id=str(user.id),
        after={"channel": channel, "new_label": label},
    )
    await db.commit()
    await db.refresh(req)
    return req


async def list_pending(
    db: AsyncSession,
    *,
    organization_id: UUID,
    for_manager: bool,
    office_ids: set[UUID] | None,
) -> list[DeviceChangeRequest]:
    q = select(DeviceChangeRequest).where(
        DeviceChangeRequest.organization_id == organization_id,
        DeviceChangeRequest.status == "PENDING",
    )
    rows = list((await db.scalars(q.order_by(DeviceChangeRequest.created_at.desc()))).all())
    if for_manager:
        # Managers approve Worker (APP) requests for their office employees
        out: list[DeviceChangeRequest] = []
        for req in rows:
            if req.channel != "APP":
                continue
            emp = await db.scalar(select(Employee).where(Employee.user_id == req.user_id))
            if emp is None:
                continue
            if office_ids is not None and emp.primary_office_id not in office_ids:
                continue
            # Skip office manager self-requests (those go to Super Admin)
            if await is_office_manager(db, req.user_id):
                continue
            out.append(req)
        return out
    # Super Admin: all pending device requests (workers + managers, APP + WEB)
    return rows


async def list_trusted_devices(
    db: AsyncSession,
    *,
    organization_id: UUID,
) -> list[dict]:
    workstations = list(
        (
            await db.scalars(
                select(UserWorkstation).where(
                    UserWorkstation.organization_id == organization_id,
                    UserWorkstation.status == "TRUSTED",
                )
            )
        ).all()
    )
    out: list[dict] = []
    for ws in workstations:
        user = await db.get(User, ws.user_id)
        out.append(
            {
                "id": str(ws.id),
                "channel": "WEB",
                "user_id": str(ws.user_id),
                "user_email": user.email if user else None,
                "user_name": user.full_name if user else None,
                "label": ws.label,
                "user_agent": ws.user_agent,
                "last_ip": ws.last_ip,
                "last_seen_at": ws.last_seen_at.isoformat() if ws.last_seen_at else None,
                "status": ws.status,
            }
        )
    # APP trusted phones via employee devices
    from app.models import EmployeeDevice

    phones = list(
        (
            await db.scalars(
                select(EmployeeDevice)
                .join(Employee, Employee.id == EmployeeDevice.employee_id)
                .where(
                    Employee.organization_id == organization_id,
                    EmployeeDevice.status == "ACTIVE",
                )
            )
        ).all()
    )
    for ph in phones:
        emp = await db.get(Employee, ph.employee_id)
        user = await db.get(User, emp.user_id) if emp and emp.user_id else None
        out.append(
            {
                "id": str(ph.id),
                "channel": "APP",
                "user_id": str(user.id) if user else None,
                "user_email": user.email if user else (emp.email if emp else None),
                "user_name": user.full_name if user else (emp.full_name if emp else None),
                "label": ph.device_model,
                "user_agent": ph.os_version,
                "last_ip": None,
                "last_seen_at": ph.last_seen_at.isoformat() if ph.last_seen_at else None,
                "status": ph.status,
            }
        )
    return out


async def revoke_trusted_device(
    db: AsyncSession,
    *,
    organization_id: UUID,
    device_id: UUID,
    channel: str,
    actor_user_id: UUID,
) -> None:
    from datetime import UTC

    from app.models import EmployeeDevice

    now = datetime.now(UTC)
    if channel == "WEB":
        ws = await db.get(UserWorkstation, device_id)
        if ws is None or ws.organization_id != organization_id:
            raise HTTPException(status_code=404, detail="Device not found")
        ws.status = "REVOKED"
        ws.revoked_at = now
        user = await db.get(User, ws.user_id)
        if user:
            user.token_version += 1
            await invalidate_user_perms(db, user.id)
    else:
        ph = await db.get(EmployeeDevice, device_id)
        if ph is None:
            raise HTTPException(status_code=404, detail="Device not found")
        emp = await db.get(Employee, ph.employee_id)
        if emp is None or emp.organization_id != organization_id:
            raise HTTPException(status_code=404, detail="Device not found")
        ph.status = "REVOKED"
        ph.revoked_at = now
        if emp.user_id:
            user = await db.get(User, emp.user_id)
            if user:
                user.token_version += 1
                await invalidate_user_perms(db, user.id)
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="devices.revoke_trusted",
        entity_type="trusted_device",
        entity_id=str(device_id),
        after={"channel": channel},
    )
    await db.commit()


async def review_request(
    db: AsyncSession,
    *,
    req: DeviceChangeRequest,
    actor_user_id: UUID,
    approve: bool,
    note: str | None,
) -> DeviceChangeRequest:
    if req.status != "PENDING":
        raise HTTPException(status_code=400, detail="Request is not pending")
    now = datetime.now(UTC)
    req.reviewed_by = actor_user_id
    req.reviewed_at = now
    req.review_note = note
    if not approve:
        req.status = "REJECTED"
        try:
            from app.modules.notifications import service as notif_service

            await notif_service.notify_device_decision(
                db,
                user_id=req.user_id,
                organization_id=req.organization_id,
                approved=False,
                label=req.new_label,
            )
        except Exception:  # noqa: BLE001
            pass
        await db.commit()
        await db.refresh(req)
        return req

    if req.channel == "WEB":
        await db.execute(
            update(UserWorkstation)
            .where(
                UserWorkstation.user_id == req.user_id,
                UserWorkstation.status == "TRUSTED",
            )
            .values(status="REVOKED", revoked_at=now)
        )
        if not req.new_secret_hash:
            raise HTTPException(status_code=400, detail="Missing new workstation secret")
        db.add(
            UserWorkstation(
                user_id=req.user_id,
                organization_id=req.organization_id,
                secret_hash=req.new_secret_hash,
                label=req.new_label or "Browser workstation",
                user_agent=req.new_user_agent,
                last_ip=req.new_ip,
                status="TRUSTED",
                last_seen_at=now,
                approved_by=actor_user_id,
            )
        )
    else:
        emp = await db.scalar(select(Employee).where(Employee.user_id == req.user_id))
        if emp is None:
            raise HTTPException(status_code=400, detail="Employee missing")
        await db.execute(
            update(EmployeeDevice)
            .where(
                EmployeeDevice.employee_id == emp.id,
                EmployeeDevice.status == "ACTIVE",
            )
            .values(status="REVOKED", revoked_at=now)
        )
        if req.new_employee_device_id:
            new_dev = await db.get(EmployeeDevice, req.new_employee_device_id)
            if new_dev is None:
                raise HTTPException(status_code=400, detail="New device missing")
            new_dev.status = "ACTIVE"
            new_dev.approved_by = actor_user_id

    # Invalidate old sessions on both channels after trust swap
    user = await db.get(User, req.user_id)
    if user:
        user.token_version += 1
        await invalidate_user_perms(db, user.id)

    req.status = "APPROVED"
    try:
        from app.modules.notifications import service as notif_service

        await notif_service.notify_device_decision(
            db,
            user_id=req.user_id,
            organization_id=req.organization_id,
            approved=True,
            label=req.new_label,
        )
    except Exception:  # noqa: BLE001
        pass
    await write_audit(
        db,
        organization_id=req.organization_id,
        actor_user_id=actor_user_id,
        action="devices.change_approve" if approve else "devices.change_reject",
        entity_type="device_change_request",
        entity_id=str(req.id),
    )
    await db.commit()
    await db.refresh(req)
    return req
