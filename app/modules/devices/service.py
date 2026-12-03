"""Device enrollment and lifecycle."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_token
from app.models import (
    DeviceChangeRequest,
    DeviceEnrollmentCode,
    Employee,
    EmployeeDevice,
    Office,
)
from app.modules.audit.service import write_audit


async def create_enrollment_code(
    db: AsyncSession,
    *,
    employee: Employee,
    actor_user_id: UUID,
) -> str:
    raw = secrets.token_urlsafe(8).upper()[:10]
    db.add(
        DeviceEnrollmentCode(
            employee_id=employee.id,
            code_hash=hash_token(raw),
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            created_by=actor_user_id,
        )
    )
    await write_audit(
        db,
        organization_id=employee.organization_id,
        actor_user_id=actor_user_id,
        action="devices.enrollment_code",
        entity_type="employee",
        entity_id=str(employee.id),
    )
    await db.commit()
    return raw


async def enroll_device(
    db: AsyncSession,
    *,
    employee: Employee,
    code: str,
    public_key: str,
    device_model: str | None,
    os_version: str | None,
    app_version: str | None,
    key_attested: bool,
    security_level: str | None,
) -> EmployeeDevice:
    row = await db.scalar(
        select(DeviceEnrollmentCode).where(
            DeviceEnrollmentCode.code_hash == hash_token(code),
            DeviceEnrollmentCode.employee_id == employee.id,
            DeviceEnrollmentCode.used_at.is_(None),
        )
    )
    if row is None or row.expires_at < datetime.now(UTC):
        raise HTTPException(status_code=400, detail="Invalid or expired enrollment code")

    auto_approve = False
    if employee.primary_office_id:
        office = await db.get(Office, employee.primary_office_id)
        if office and (office.policy or {}).get("auto_approve_devices"):
            auto_approve = True

    active = await db.scalar(
        select(EmployeeDevice).where(
            EmployeeDevice.employee_id == employee.id,
            EmployeeDevice.status == "ACTIVE",
        )
    )
    status_val = "ACTIVE" if auto_approve and active is None else "PENDING"
    if status_val == "ACTIVE" and active is not None:
        status_val = "PENDING"

    device = EmployeeDevice(
        employee_id=employee.id,
        public_key=public_key,
        key_alg="ES256",
        key_attested=key_attested,
        security_level=security_level,
        device_model=device_model,
        os_version=os_version,
        app_version=app_version,
        status=status_val,
        registered_at=datetime.now(UTC),
    )
    row.used_at = datetime.now(UTC)
    db.add(device)
    await db.flush()

    # If a trusted phone already exists, open a change-request (one pending max).
    if active is not None and employee.user_id is not None:
        existing_req = await db.scalar(
            select(DeviceChangeRequest).where(
                DeviceChangeRequest.user_id == employee.user_id,
                DeviceChangeRequest.channel == "APP",
                DeviceChangeRequest.status == "PENDING",
            )
        )
        if existing_req is None:
            db.add(
                DeviceChangeRequest(
                    user_id=employee.user_id,
                    organization_id=employee.organization_id,
                    channel="APP",
                    status="PENDING",
                    old_device_id=active.id,
                    old_label=active.device_model,
                    new_public_key=public_key,
                    new_employee_device_id=device.id,
                    new_label=device_model,
                )
            )

    await write_audit(
        db,
        organization_id=employee.organization_id,
        actor_user_id=None,
        action="devices.enroll",
        entity_type="employee_device",
        entity_id=str(device.id),
        after={"status": device.status},
    )
    await db.commit()
    await db.refresh(device)
    return device


async def approve_device(
    db: AsyncSession,
    *,
    device: EmployeeDevice,
    organization_id: UUID,
    actor_user_id: UUID,
) -> EmployeeDevice:
    # revoke other active
    await db.execute(
        update(EmployeeDevice)
        .where(
            EmployeeDevice.employee_id == device.employee_id,
            EmployeeDevice.status == "ACTIVE",
            EmployeeDevice.id != device.id,
        )
        .values(status="REVOKED", revoked_at=datetime.now(UTC))
    )
    device.status = "ACTIVE"
    device.approved_by = actor_user_id
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="devices.approve",
        entity_type="employee_device",
        entity_id=str(device.id),
    )
    await db.commit()
    await db.refresh(device)
    return device


async def revoke_device(
    db: AsyncSession,
    *,
    device: EmployeeDevice,
    organization_id: UUID,
    actor_user_id: UUID,
) -> None:
    device.status = "REVOKED"
    device.revoked_at = datetime.now(UTC)
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="devices.revoke",
        entity_type="employee_device",
        entity_id=str(device.id),
    )
    await db.commit()
