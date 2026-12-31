"""Screen BFF — one GET per UI screen, date/office scoped."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.modules.screens import service as screens

router = APIRouter(prefix="/api/v1/screens", tags=["screens"])


@router.get("/owner-dashboard")
async def screen_owner_dashboard(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    work_date: Annotated[date | None, Query(alias="date")] = None,
) -> dict[str, Any]:
    return await screens.owner_dashboard(
        db, user=current.user, actor=current.actor, work_date=work_date
    )


screen_owner_dashboard.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/attendance-live")
async def screen_attendance_live(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
    office_id: Annotated[UUID | None, Query()] = None,
) -> dict[str, Any]:
    return await screens.attendance_live(db, actor=current.actor, office_id=office_id)


@router.get("/hr-desk")
async def screen_hr_desk(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    return await screens.hr_desk(db, actor=current.actor)


screen_hr_desk.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/people")
async def screen_people(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("employees.view"))],
    office_id: Annotated[UUID | None, Query()] = None,
) -> dict[str, Any]:
    return await screens.people_screen(db, actor=current.actor, office_id=office_id)


@router.get("/payroll")
async def screen_payroll(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.review"))],
    period_id: Annotated[UUID | None, Query()] = None,
) -> dict[str, Any]:
    return await screens.payroll_screen(db, actor=current.actor, period_id=period_id)


@router.get("/employee-home")
async def screen_employee_home(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    return await screens.employee_home(db, user=current.user, actor=current.actor)


screen_employee_home.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/employee-schedule")
async def screen_employee_schedule(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
) -> dict[str, Any]:
    from app.modules.roster import service as roster_service

    return await roster_service.employee_schedule_screen(
        db, actor=current.actor, date_from=date_from, date_to=date_to
    )


screen_employee_schedule.__permission__ = "authenticated"  # type: ignore[attr-defined]
