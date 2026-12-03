from __future__ import annotations

from datetime import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import Shift
from app.modules.audit.service import write_audit
from app.modules.rbac.service import is_super_admin, load_grants

router = APIRouter(prefix="/api/v1/shifts", tags=["shifts"])


class ShiftIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    start_time: str  # HH:MM
    end_time: str
    break_minutes: int = 60
    grace_minutes: int = Field(default=10, ge=0, le=120)
    is_overnight: bool = False
    weekly_off: list[int] = Field(default_factory=lambda: [5, 6])
    is_active: bool = True


class ShiftOut(BaseModel):
    id: str
    name: str
    start_time: str
    end_time: str
    break_minutes: int
    grace_minutes: int
    is_overnight: bool
    weekly_off: list
    is_active: bool


def _parse_time(s: str) -> time:
    parts = s.split(":")
    return time(int(parts[0]), int(parts[1]))


def _out(s: Shift) -> ShiftOut:
    return ShiftOut(
        id=str(s.id),
        name=s.name,
        start_time=s.start_time.strftime("%H:%M"),
        end_time=s.end_time.strftime("%H:%M"),
        break_minutes=s.break_minutes,
        grace_minutes=s.grace_minutes,
        is_overnight=s.is_overnight,
        weekly_off=list(s.weekly_off or []),
        is_active=s.is_active,
    )


@router.get("", response_model=list[ShiftOut])
async def list_shifts(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[ShiftOut]:
    """Read-only list for attendance/HR viewers; manage stays on write routes."""
    grants = await load_grants(db, current.actor)
    allowed = await is_super_admin(db, current.actor) or any(
        code in grants
        for code in (
            "shifts.manage",
            "attendance.view",
            "leave.view",
            "leave.approve",
            "employees.view",
            "employees.create",
            "users.manage",
        )
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="Forbidden")
    rows = (
        await db.scalars(
            select(Shift).where(Shift.organization_id == current.actor.organization_id)
        )
    ).all()
    return [_out(s) for s in rows]


list_shifts.__permission__ = "shifts.manage|attendance.view"  # type: ignore[attr-defined]


@router.post("", response_model=ShiftOut, status_code=status.HTTP_201_CREATED)
async def create_shift(
    payload: ShiftIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> ShiftOut:
    row = Shift(
        organization_id=current.actor.organization_id,
        name=payload.name,
        start_time=_parse_time(payload.start_time),
        end_time=_parse_time(payload.end_time),
        break_minutes=payload.break_minutes,
        grace_minutes=payload.grace_minutes,
        is_overnight=payload.is_overnight,
        weekly_off=payload.weekly_off,
        is_active=payload.is_active,
    )
    db.add(row)
    await db.flush()
    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="shifts.create",
        entity_type="shift",
        entity_id=str(row.id),
        after={"name": row.name},
    )
    await db.commit()
    await db.refresh(row)
    return _out(row)


@router.patch("/{shift_id}", response_model=ShiftOut)
async def update_shift(
    shift_id: UUID,
    payload: ShiftIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("shifts.manage"))],
) -> ShiftOut:
    row = await db.get(Shift, shift_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row.name = payload.name
    row.start_time = _parse_time(payload.start_time)
    row.end_time = _parse_time(payload.end_time)
    row.break_minutes = payload.break_minutes
    row.grace_minutes = payload.grace_minutes
    row.is_overnight = payload.is_overnight
    row.weekly_off = payload.weekly_off
    row.is_active = payload.is_active
    await db.commit()
    await db.refresh(row)
    return _out(row)
