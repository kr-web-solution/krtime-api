"""Roster, open shifts, swaps, rotations."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import Employee
from app.models.workforce import OpenShift, ShiftRotation, ShiftSwapRequest
from app.modules.roster import service as roster
from app.modules.screens import cache as screen_cache

router = APIRouter(prefix="/api/v1/roster", tags=["roster"])


class AssignIn(BaseModel):
    employee_id: UUID
    office_id: UUID
    work_date: date
    shift_id: UUID | None = None
    status: str = "ASSIGNED"
    notes: str | None = None


class OpenShiftIn(BaseModel):
    office_id: UUID
    shift_id: UUID
    work_date: date
    slots: int = Field(default=1, ge=1, le=100)


class SwapIn(BaseModel):
    requester_assignment_id: UUID
    target_employee_id: UUID | None = None
    target_assignment_id: UUID | None = None
    reason: str | None = None


class RotationIn(BaseModel):
    name: str
    office_id: UUID | None = None
    pattern: list[dict[str, Any]] = Field(default_factory=list)
    cycle_days: int = Field(default=7, ge=1, le=90)


@router.get("/office")
async def office_roster(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
    office_id: Annotated[UUID, Query()],
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
) -> dict[str, Any]:
    return await roster.list_office_roster(
        db,
        org_id=current.actor.organization_id,
        office_id=office_id,
        date_from=date_from,
        date_to=date_to,
    )


@router.post("/assign")
async def assign(
    payload: AssignIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> dict[str, Any]:
    row = await roster.upsert_assignment(
        db,
        org_id=current.actor.organization_id,
        employee_id=payload.employee_id,
        office_id=payload.office_id,
        work_date=payload.work_date,
        shift_id=payload.shift_id,
        status=payload.status,
        notes=payload.notes,
    )
    await db.commit()
    return {
        "id": str(row.id),
        "employee_id": str(row.employee_id),
        "work_date": row.work_date.isoformat(),
        "status": row.status,
    }


@router.post("/open-shifts")
async def create_open_shift(
    payload: OpenShiftIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> dict[str, Any]:
    now = datetime.now(UTC)
    row = OpenShift(
        id=uuid4(),
        organization_id=current.actor.organization_id,
        office_id=payload.office_id,
        shift_id=payload.shift_id,
        work_date=payload.work_date,
        slots=payload.slots,
        filled=0,
        status="OPEN",
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.commit()
    await screen_cache.invalidate(current.actor.organization_id, "attendance-live")
    return {"id": str(row.id), "status": row.status, "slots": row.slots}


@router.post("/swaps")
async def request_swap(
    payload: SwapIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile")
    req = await roster.create_swap(
        db,
        org_id=current.actor.organization_id,
        requester_employee_id=emp.id,
        requester_assignment_id=payload.requester_assignment_id,
        target_employee_id=payload.target_employee_id,
        target_assignment_id=payload.target_assignment_id,
        reason=payload.reason,
    )
    await db.commit()
    return {"id": str(req.id), "status": req.status}


request_swap.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/swaps/{swap_id}/approve")
async def approve_swap(
    swap_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> dict[str, Any]:
    req = await roster.approve_swap(db, org_id=current.actor.organization_id, swap_id=swap_id)
    await db.commit()
    return {"id": str(req.id), "status": req.status}


@router.post("/swaps/{swap_id}/reject")
async def reject_swap(
    swap_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> dict[str, Any]:
    req = await db.get(ShiftSwapRequest, swap_id)
    if req is None or req.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    req.status = "REJECTED"
    req.updated_at = datetime.now(UTC)
    await db.commit()
    return {"id": str(req.id), "status": req.status}


@router.post("/rotations")
async def create_rotation(
    payload: RotationIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> dict[str, Any]:
    now = datetime.now(UTC)
    row = ShiftRotation(
        id=uuid4(),
        organization_id=current.actor.organization_id,
        name=payload.name,
        office_id=payload.office_id,
        pattern=payload.pattern,
        cycle_days=payload.cycle_days,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.commit()
    return {"id": str(row.id), "name": row.name, "cycle_days": row.cycle_days}


@router.get("/swaps/pending")
async def pending_swaps(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(ShiftSwapRequest).where(
            ShiftSwapRequest.organization_id == current.actor.organization_id,
            ShiftSwapRequest.status == "PENDING",
        )
    )
    return [
        {
            "id": str(r.id),
            "requester_employee_id": str(r.requester_employee_id),
            "target_employee_id": str(r.target_employee_id) if r.target_employee_id else None,
            "status": r.status,
            "reason": r.reason,
        }
        for r in rows
    ]
