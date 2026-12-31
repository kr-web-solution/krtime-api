"""Break start/end mutations."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user
from app.models import AttendanceSession, Employee
from app.models.workforce import BreakEvent
from app.modules.screens import cache as screen_cache

router = APIRouter(prefix="/api/v1/breaks", tags=["breaks"])


class BreakStartIn(BaseModel):
    paid: bool = True
    notes: str | None = Field(default=None, max_length=255)


async def _open_session(db: AsyncSession, emp_id) -> AttendanceSession:
    row = await db.scalar(
        select(AttendanceSession)
        .where(AttendanceSession.employee_id == emp_id, AttendanceSession.status == "OPEN")
        .order_by(AttendanceSession.check_in_at.desc())
        .limit(1)
    )
    if row is None:
        raise HTTPException(status_code=400, detail="NOT_CHECKED_IN")
    return row


@router.post("/start")
async def start_break(
    payload: BreakStartIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile")
    session = await _open_session(db, emp.id)
    existing = await db.scalar(
        select(BreakEvent).where(
            BreakEvent.attendance_session_id == session.id,
            BreakEvent.ended_at.is_(None),
        )
    )
    if existing:
        raise HTTPException(status_code=400, detail="BREAK_ALREADY_OPEN")
    now = datetime.now(UTC)
    ev = BreakEvent(
        id=uuid4(),
        organization_id=current.actor.organization_id,
        attendance_session_id=session.id,
        employee_id=emp.id,
        started_at=now,
        paid=payload.paid,
        source="APP",
        notes=payload.notes,
        created_at=now,
        updated_at=now,
    )
    db.add(ev)
    await db.commit()
    await screen_cache.invalidate(current.actor.organization_id, "employee-home", "attendance-live")
    await screen_cache.publish_screen_refresh(current.actor.organization_id, "employee-home")
    return {
        "id": str(ev.id),
        "started_at": ev.started_at.isoformat(),
        "paid": ev.paid,
        "on_break": True,
    }


start_break.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/end")
async def end_break(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile")
    session = await _open_session(db, emp.id)
    ev = await db.scalar(
        select(BreakEvent).where(
            BreakEvent.attendance_session_id == session.id,
            BreakEvent.ended_at.is_(None),
        )
    )
    if ev is None:
        raise HTTPException(status_code=400, detail="NO_OPEN_BREAK")
    now = datetime.now(UTC)
    ev.ended_at = now
    ev.updated_at = now
    minutes = int(max(0, (now - ev.started_at).total_seconds() // 60))
    await db.commit()
    await screen_cache.invalidate(current.actor.organization_id, "employee-home", "attendance-live")
    await screen_cache.publish_screen_refresh(current.actor.organization_id, "employee-home")
    return {
        "id": str(ev.id),
        "started_at": ev.started_at.isoformat(),
        "ended_at": ev.ended_at.isoformat(),
        "minutes": minutes,
        "paid": ev.paid,
        "on_break": False,
    }


end_break.__permission__ = "authenticated"  # type: ignore[attr-defined]
