from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import Employee, EmployeeDevice
from app.modules.devices import service as devices_service
from app.modules.rbac.service import office_filter_for_permission
from app.modules.devices.schemas import (
    DeviceEnrollIn,
    DeviceOut,
    EnrollmentCodeCreate,
    EnrollmentCodeOut,
)

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])


def _out(d: EmployeeDevice) -> DeviceOut:
    return DeviceOut(
        id=str(d.id),
        employee_id=str(d.employee_id),
        status=d.status,
        key_attested=d.key_attested,
        security_level=d.security_level,
        device_model=d.device_model,
        os_version=d.os_version,
        app_version=d.app_version,
        registered_at=d.registered_at.isoformat(),
        revoked_at=d.revoked_at.isoformat() if d.revoked_at else None,
    )


@router.post("/enrollment-codes", response_model=EnrollmentCodeOut)
async def create_enrollment_code(
    payload: EnrollmentCodeCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("devices.approve"))],
) -> EnrollmentCodeOut:
    emp = await db.get(Employee, UUID(payload.employee_id))
    if emp is None or emp.organization_id != current.actor.organization_id or emp.deleted_at:
        raise HTTPException(status_code=404, detail="Employee not found")
    code = await devices_service.create_enrollment_code(
        db, employee=emp, actor_user_id=current.user.id
    )
    return EnrollmentCodeOut(employee_id=str(emp.id), code=code)


@router.post("/enroll", response_model=DeviceOut, status_code=status.HTTP_201_CREATED)
async def enroll_device(
    payload: DeviceEnrollIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> DeviceOut:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile linked")
    device = await devices_service.enroll_device(
        db,
        employee=emp,
        code=payload.code,
        public_key=payload.public_key,
        device_model=payload.device_model,
        os_version=payload.os_version,
        app_version=payload.app_version,
        key_attested=payload.key_attested,
        security_level=payload.security_level,
    )
    return _out(device)


enroll_device.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("", response_model=list[DeviceOut])
async def list_devices(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("devices.view"))],
    employee_id: str | None = None,
) -> list[DeviceOut]:
    q = (
        select(EmployeeDevice)
        .join(Employee, Employee.id == EmployeeDevice.employee_id)
        .where(Employee.organization_id == current.actor.organization_id)
    )
    if employee_id:
        q = q.where(EmployeeDevice.employee_id == UUID(employee_id))
    allowed = await office_filter_for_permission(db, current.actor, "devices.view")
    if allowed is not None:
        if not allowed:
            return []
        q = q.where(Employee.primary_office_id.in_(allowed))
    rows = (await db.scalars(q.order_by(EmployeeDevice.registered_at.desc()))).all()
    return [_out(d) for d in rows]


@router.get("/mine", response_model=list[DeviceOut])
async def my_devices(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[DeviceOut]:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        return []
    rows = (
        await db.scalars(
            select(EmployeeDevice)
            .where(EmployeeDevice.employee_id == emp.id)
            .order_by(EmployeeDevice.registered_at.desc())
        )
    ).all()
    return [_out(d) for d in rows]


my_devices.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/{device_id}/approve", response_model=DeviceOut)
async def approve_device(
    device_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("devices.approve"))],
) -> DeviceOut:
    device = await db.get(EmployeeDevice, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Not found")
    emp = await db.get(Employee, device.employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    device = await devices_service.approve_device(
        db,
        device=device,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
    )
    return _out(device)


@router.post("/{device_id}/revoke", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def revoke_device(
    device_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("devices.revoke"))],
) -> Response:
    device = await db.get(EmployeeDevice, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Not found")
    emp = await db.get(Employee, device.employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await devices_service.revoke_device(
        db,
        device=device,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
