from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import Employee, OvertimeRequest, RegularizationRequest
from app.modules.rbac.service import is_super_admin, load_grants
from app.modules.regularization import service as reg_service

router = APIRouter(prefix="/api/v1/regularizations", tags=["regularizations"])
ot_router = APIRouter(prefix="/api/v1/overtime", tags=["overtime"])


class RegIn(BaseModel):
    work_date: date
    requested_check_in: datetime | None = None
    requested_check_out: datetime | None = None
    reason: str = Field(min_length=3, max_length=1000)


class RegOut(BaseModel):
    id: str
    employee_id: str
    work_date: date
    status: str
    reason: str
    attendance_session_id: str | None


class DecideIn(BaseModel):
    note: str | None = None


def _out(r: RegularizationRequest) -> RegOut:
    return RegOut(
        id=str(r.id),
        employee_id=str(r.employee_id),
        work_date=r.work_date,
        status=r.status,
        reason=r.reason,
        attendance_session_id=str(r.attendance_session_id)
        if r.attendance_session_id
        else None,
    )


@router.post("", response_model=RegOut, status_code=201)
async def create_reg(
    payload: RegIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("regularization.request"))],
) -> RegOut:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile")
    row = await reg_service.create_request(
        db,
        employee=emp,
        work_date=payload.work_date,
        check_in=payload.requested_check_in,
        check_out=payload.requested_check_out,
        reason=payload.reason,
        actor_user_id=current.user.id,
    )
    return _out(row)


@router.get("", response_model=list[RegOut])
async def list_reg(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    status_filter: str | None = None,
) -> list[RegOut]:
    """Approvers see org queue; requesters see their own rows only."""
    grants = await load_grants(db, current.actor)
    can_approve = await is_super_admin(db, current.actor) or "regularization.approve" in grants
    can_request = "regularization.request" in grants
    if not can_approve and not can_request:
        raise HTTPException(status_code=403, detail="Forbidden")

    q = select(RegularizationRequest).where(
        RegularizationRequest.organization_id == current.actor.organization_id
    )
    if not can_approve:
        emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
        if emp is None:
            return []
        q = q.where(RegularizationRequest.employee_id == emp.id)
    if status_filter:
        q = q.where(RegularizationRequest.status == status_filter)
    rows = (
        await db.scalars(q.order_by(RegularizationRequest.created_at.desc()).limit(100))
    ).all()
    return [_out(r) for r in rows]


list_reg.__permission__ = "regularization.approve|regularization.request"  # type: ignore[attr-defined]


@router.post("/{request_id}/approve", response_model=RegOut)
async def approve_reg(
    request_id: UUID,
    payload: DecideIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("regularization.approve"))],
) -> RegOut:
    row = await db.get(RegularizationRequest, request_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await reg_service.decide(
        db, row=row, approve=True, actor_user_id=current.user.id, note=payload.note
    )
    return _out(row)


@router.post("/{request_id}/reject", response_model=RegOut)
async def reject_reg(
    request_id: UUID,
    payload: DecideIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("regularization.approve"))],
) -> RegOut:
    row = await db.get(RegularizationRequest, request_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await reg_service.decide(
        db, row=row, approve=False, actor_user_id=current.user.id, note=payload.note
    )
    return _out(row)


@router.post("/{request_id}/cancel", response_model=RegOut)
async def cancel_reg(
    request_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("regularization.request"))],
) -> RegOut:
    row = await db.get(RegularizationRequest, request_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await reg_service.cancel(db, row=row)
    return _out(row)


class OtIn(BaseModel):
    work_date: date
    minutes: int = Field(gt=0, le=24 * 60)
    reason: str | None = None


class OtOut(BaseModel):
    id: str
    employee_id: str
    work_date: date
    minutes: int
    status: str


@ot_router.post("", response_model=OtOut, status_code=201)
async def create_ot(
    payload: OtIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
) -> OtOut:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile")
    row = OvertimeRequest(
        employee_id=emp.id,
        organization_id=emp.organization_id,
        work_date=payload.work_date,
        minutes=payload.minutes,
        reason=payload.reason,
        status="PENDING",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return OtOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        work_date=row.work_date,
        minutes=row.minutes,
        status=row.status,
    )


@ot_router.post("/{request_id}/approve", response_model=OtOut)
async def approve_ot(
    request_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.correct"))],
) -> OtOut:
    from datetime import UTC, datetime

    row = await db.get(OvertimeRequest, request_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    if row.status != "PENDING":
        raise HTTPException(status_code=400, detail="Not pending")
    row.status = "APPROVED"
    row.approver_id = current.user.id
    row.decided_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(row)
    return OtOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        work_date=row.work_date,
        minutes=row.minutes,
        status=row.status,
    )
