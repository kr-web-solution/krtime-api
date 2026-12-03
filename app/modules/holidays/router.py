from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import Holiday, HolidayCalendar

router = APIRouter(prefix="/api/v1/holidays", tags=["holidays"])


class CalendarIn(BaseModel):
    name: str
    year: int
    office_id: str | None = None


class CalendarOut(BaseModel):
    id: str
    name: str
    year: int
    office_id: str | None


class HolidayIn(BaseModel):
    date: date
    name: str = Field(min_length=1, max_length=160)
    kind: str = "PUBLIC"


class HolidayOut(BaseModel):
    id: str
    calendar_id: str
    date: date
    name: str
    kind: str


@router.get("/calendars", response_model=list[CalendarOut])
async def list_calendars(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("holidays.manage"))],
) -> list[CalendarOut]:
    rows = (
        await db.scalars(
            select(HolidayCalendar).where(
                HolidayCalendar.organization_id == current.actor.organization_id
            )
        )
    ).all()
    return [
        CalendarOut(
            id=str(c.id),
            name=c.name,
            year=c.year,
            office_id=str(c.office_id) if c.office_id else None,
        )
        for c in rows
    ]


@router.post("/calendars", response_model=CalendarOut, status_code=201)
async def create_calendar(
    payload: CalendarIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("holidays.manage"))],
) -> CalendarOut:
    row = HolidayCalendar(
        organization_id=current.actor.organization_id,
        name=payload.name,
        year=payload.year,
        office_id=UUID(payload.office_id) if payload.office_id else None,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return CalendarOut(
        id=str(row.id),
        name=row.name,
        year=row.year,
        office_id=str(row.office_id) if row.office_id else None,
    )


@router.get("/calendars/{calendar_id}/days", response_model=list[HolidayOut])
async def list_days(
    calendar_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("holidays.manage"))],
) -> list[HolidayOut]:
    cal = await db.get(HolidayCalendar, calendar_id)
    if cal is None or cal.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    rows = (
        await db.scalars(select(Holiday).where(Holiday.calendar_id == calendar_id))
    ).all()
    return [
        HolidayOut(
            id=str(h.id),
            calendar_id=str(h.calendar_id),
            date=h.date,
            name=h.name,
            kind=h.kind,
        )
        for h in rows
    ]


@router.post("/calendars/{calendar_id}/days", response_model=HolidayOut, status_code=201)
async def add_day(
    calendar_id: UUID,
    payload: HolidayIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("holidays.manage"))],
) -> HolidayOut:
    cal = await db.get(HolidayCalendar, calendar_id)
    if cal is None or cal.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = Holiday(
        calendar_id=calendar_id,
        date=payload.date,
        name=payload.name,
        kind=payload.kind,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return HolidayOut(
        id=str(row.id),
        calendar_id=str(row.calendar_id),
        date=row.date,
        name=row.name,
        kind=row.kind,
    )


@router.delete("/days/{holiday_id}", status_code=204, response_class=Response)
async def delete_day(
    holiday_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("holidays.manage"))],
) -> Response:
    row = await db.get(Holiday, holiday_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Not found")
    cal = await db.get(HolidayCalendar, row.calendar_id)
    if cal is None or cal.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await db.delete(row)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
