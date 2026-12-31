"""Roster assignments, open shifts, swaps, schedule screens."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Employee, Office, Shift
from app.models.workforce import OpenShift, RosterAssignment, ShiftSwapRequest
from app.modules.rbac.service import Actor
from app.modules.screens import cache as screen_cache


async def employee_schedule_screen(
    db: AsyncSession,
    *,
    actor: Actor,
    date_from: date,
    date_to: date,
) -> dict[str, Any]:
    if date_to < date_from:
        raise HTTPException(status_code=400, detail="Invalid date range")
    if (date_to - date_from).days > 62:
        raise HTTPException(status_code=400, detail="Range too large (max 62 days)")

    emp_id = actor.employee_id
    if emp_id is None:
        return {
            "from": date_from.isoformat(),
            "to": date_to.isoformat(),
            "days": [],
            "generated_at": datetime.now(UTC).isoformat(),
        }

    rows = list(
        await db.scalars(
            select(RosterAssignment).where(
                RosterAssignment.employee_id == emp_id,
                RosterAssignment.work_date >= date_from,
                RosterAssignment.work_date <= date_to,
            )
        )
    )
    by_date = {r.work_date: r for r in rows}
    shift_ids = {r.shift_id for r in rows if r.shift_id}
    shifts: dict[UUID, Shift] = {}
    if shift_ids:
        for s in await db.scalars(select(Shift).where(Shift.id.in_(shift_ids))):
            shifts[s.id] = s

    days = []
    cur = date_from
    while cur <= date_to:
        r = by_date.get(cur)
        shift_out = None
        if r and r.shift_id and r.shift_id in shifts:
            s = shifts[r.shift_id]
            shift_out = {
                "id": str(s.id),
                "name": s.name,
                "start_time": s.start_time.isoformat() if s.start_time else None,
                "end_time": s.end_time.isoformat() if s.end_time else None,
            }
        days.append(
            {
                "date": cur.isoformat(),
                "assignment_id": str(r.id) if r else None,
                "status": r.status if r else "OFF",
                "office_id": str(r.office_id) if r else None,
                "shift": shift_out,
            }
        )
        cur += timedelta(days=1)

    return {
        "from": date_from.isoformat(),
        "to": date_to.isoformat(),
        "days": days,
        "generated_at": datetime.now(UTC).isoformat(),
    }


async def upsert_assignment(
    db: AsyncSession,
    *,
    org_id: UUID,
    employee_id: UUID,
    office_id: UUID,
    work_date: date,
    shift_id: UUID | None,
    status: str = "ASSIGNED",
    notes: str | None = None,
) -> RosterAssignment:
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != org_id or emp.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Employee not found in organization")
    office = await db.get(Office, office_id)
    if office is None or office.organization_id != org_id or office.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Office not found in organization")
    if shift_id is not None:
        shift = await db.get(Shift, shift_id)
        if shift is None or shift.organization_id != org_id:
            raise HTTPException(status_code=404, detail="Shift not found in organization")
    row = await db.scalar(
        select(RosterAssignment).where(
            RosterAssignment.organization_id == org_id,
            RosterAssignment.employee_id == employee_id,
            RosterAssignment.work_date == work_date,
        )
    )
    now = datetime.now(UTC)
    if row:
        row.office_id = office_id
        row.shift_id = shift_id
        row.status = status
        row.notes = notes
        row.updated_at = now
    else:
        row = RosterAssignment(
            id=uuid4(),
            organization_id=org_id,
            employee_id=employee_id,
            office_id=office_id,
            shift_id=shift_id,
            work_date=work_date,
            status=status,
            notes=notes,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
    await db.flush()
    await screen_cache.invalidate(org_id, "employee-home", "employee-schedule", "attendance-live")
    return row


async def list_office_roster(
    db: AsyncSession,
    *,
    org_id: UUID,
    office_id: UUID,
    date_from: date,
    date_to: date,
) -> dict[str, Any]:
    rows = list(
        await db.scalars(
            select(RosterAssignment).where(
                RosterAssignment.organization_id == org_id,
                RosterAssignment.office_id == office_id,
                RosterAssignment.work_date >= date_from,
                RosterAssignment.work_date <= date_to,
            )
        )
    )
    open_rows = list(
        await db.scalars(
            select(OpenShift).where(
                OpenShift.organization_id == org_id,
                OpenShift.office_id == office_id,
                OpenShift.work_date >= date_from,
                OpenShift.work_date <= date_to,
            )
        )
    )
    return {
        "office_id": str(office_id),
        "from": date_from.isoformat(),
        "to": date_to.isoformat(),
        "assignments": [
            {
                "id": str(r.id),
                "employee_id": str(r.employee_id),
                "shift_id": str(r.shift_id) if r.shift_id else None,
                "work_date": r.work_date.isoformat(),
                "status": r.status,
            }
            for r in rows
        ],
        "open_shifts": [
            {
                "id": str(o.id),
                "shift_id": str(o.shift_id),
                "work_date": o.work_date.isoformat(),
                "slots": o.slots,
                "filled": o.filled,
                "status": o.status,
            }
            for o in open_rows
        ],
        "coverage": {
            "assigned": len(rows),
            "open_slots": sum(max(0, o.slots - o.filled) for o in open_rows),
        },
        "generated_at": datetime.now(UTC).isoformat(),
    }


async def create_swap(
    db: AsyncSession,
    *,
    org_id: UUID,
    requester_employee_id: UUID,
    requester_assignment_id: UUID,
    target_employee_id: UUID | None,
    target_assignment_id: UUID | None,
    reason: str | None,
) -> ShiftSwapRequest:
    req_assignment = await db.get(RosterAssignment, requester_assignment_id)
    if req_assignment is None or req_assignment.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Requester assignment not found in organization")
    if target_employee_id is not None:
        target_emp = await db.get(Employee, target_employee_id)
        if target_emp is None or target_emp.organization_id != org_id or target_emp.deleted_at is not None:
            raise HTTPException(status_code=404, detail="Target employee not found in organization")
    if target_assignment_id is not None:
        target_assignment = await db.get(RosterAssignment, target_assignment_id)
        if target_assignment is None or target_assignment.organization_id != org_id:
            raise HTTPException(status_code=404, detail="Target assignment not found in organization")
    now = datetime.now(UTC)
    req = ShiftSwapRequest(
        id=uuid4(),
        organization_id=org_id,
        requester_employee_id=requester_employee_id,
        target_employee_id=target_employee_id,
        requester_assignment_id=requester_assignment_id,
        target_assignment_id=target_assignment_id,
        status="PENDING",
        reason=reason,
        created_at=now,
        updated_at=now,
    )
    db.add(req)
    await db.flush()
    return req


async def approve_swap(db: AsyncSession, *, org_id: UUID, swap_id: UUID) -> ShiftSwapRequest:
    req = await db.get(ShiftSwapRequest, swap_id)
    if req is None or req.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Swap not found")
    if req.status != "PENDING":
        raise HTTPException(status_code=400, detail="Not pending")
    a = await db.get(RosterAssignment, req.requester_assignment_id)
    b = await db.get(RosterAssignment, req.target_assignment_id) if req.target_assignment_id else None
    if a is None:
        raise HTTPException(status_code=400, detail="Assignment missing")
    if b:
        a.employee_id, b.employee_id = b.employee_id, a.employee_id
        a.status = "SWAPPED"
        b.status = "SWAPPED"
    else:
        a.status = "SWAPPED"
    req.status = "APPROVED"
    req.updated_at = datetime.now(UTC)
    await db.flush()
    await screen_cache.invalidate(org_id, "employee-home", "employee-schedule")
    return req
