"""Reports and CSV exports."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import AttendanceSession, Employee, PayrollPeriod, PayrollRun, PayrollRunEmployee
from app.modules.rbac.service import assert_office_access, office_filter_for_permission
from app.modules.reports.branches import BranchesLiveResponse, branches_live

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


@router.get("/branches/live", response_model=BranchesLiveResponse)
async def branches_live_report(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
    office_id: Annotated[UUID | None, Query()] = None,
    include_coverage: Annotated[bool, Query()] = True,
) -> BranchesLiveResponse:
    """Per-office live KPIs: expected on shift, present, outside, net-off, open alerts."""
    allowed = await office_filter_for_permission(db, current.actor, "attendance.view")
    if office_id is not None:
        await assert_office_access(db, current.actor, "attendance.view", office_id)
    return await branches_live(
        db,
        organization_id=current.actor.organization_id,
        allowed_offices=allowed,
        office_id=office_id,
        include_coverage=include_coverage,
    )


branches_live_report.__permission__ = "attendance.view"  # type: ignore[attr-defined]


@router.get("/payroll-register")
async def payroll_register_csv(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.prepare"))],
    run_id: Annotated[UUID, Query()],
) -> Response:
    run = await db.get(PayrollRun, run_id)
    if run is None or run.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Run not found")
    period = await db.get(PayrollPeriod, run.period_id)
    rows = (
        await db.scalars(
            select(PayrollRunEmployee).where(PayrollRunEmployee.run_id == run.id)
        )
    ).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "employee_id",
            "period",
            "paid_days",
            "lop_days",
            "gross",
            "deductions",
            "employer_contrib",
            "net",
            "status",
        ]
    )
    label = f"{period.year}-{period.month:02d}" if period else ""
    for r in rows:
        w.writerow(
            [
                str(r.employee_id),
                label,
                str(r.paid_days),
                str(r.lop_days),
                str(r.gross),
                str(r.total_deductions),
                str(r.employer_contrib),
                str(r.net),
                r.status,
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="payroll_register_{run_id}.csv"'
        },
    )


@router.get("/attendance")
async def attendance_report_csv(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
    from_date: Annotated[date, Query()],
    to_date: Annotated[date, Query()],
    office_id: Annotated[UUID | None, Query()] = None,
) -> Response:
    if to_date < from_date:
        raise HTTPException(status_code=400, detail="to_date must be >= from_date")
    if (to_date - from_date).days > 366:
        raise HTTPException(status_code=400, detail="Range max 366 days")

    allowed = await office_filter_for_permission(db, current.actor, "attendance.view")
    if office_id is not None:
        await assert_office_access(db, current.actor, "attendance.view", office_id)

    q = (
        select(AttendanceSession, Employee)
        .join(Employee, Employee.id == AttendanceSession.employee_id)
        .where(
            AttendanceSession.organization_id == current.actor.organization_id,
            AttendanceSession.work_date >= from_date,
            AttendanceSession.work_date <= to_date,
        )
    )
    if office_id is not None:
        q = q.where(AttendanceSession.office_id == office_id)
    elif allowed is not None:
        if not allowed:
            return Response(
                content="work_date,employee_code,employee_name,office_id,status,check_in_at,check_out_at,total_minutes,late_minutes,early_leave_minutes,check_in_assurance,check_out_assurance,flags\n",
                media_type="text/csv",
                headers={
                    "Content-Disposition": f'attachment; filename="attendance_{from_date.isoformat()}_{to_date.isoformat()}.csv"'
                },
            )
        q = q.where(AttendanceSession.office_id.in_(allowed))

    rows = (await db.execute(q.order_by(AttendanceSession.work_date, Employee.full_name))).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "work_date",
            "employee_code",
            "employee_name",
            "office_id",
            "status",
            "check_in_at",
            "check_out_at",
            "total_minutes",
            "late_minutes",
            "early_leave_minutes",
            "check_in_assurance",
            "check_out_assurance",
            "flags",
        ]
    )
    for session, emp in rows:
        flags = session.flags if isinstance(session.flags, list) else []
        w.writerow(
            [
                session.work_date.isoformat(),
                emp.employee_code,
                emp.full_name,
                str(session.office_id),
                session.status,
                session.check_in_at.isoformat() if session.check_in_at else "",
                session.check_out_at.isoformat() if session.check_out_at else "",
                session.total_minutes if session.total_minutes is not None else "",
                session.late_minutes if session.late_minutes is not None else "",
                session.early_leave_minutes
                if session.early_leave_minutes is not None
                else "",
                session.check_in_assurance or "",
                session.check_out_assurance or "",
                "|".join(str(f) for f in flags),
            ]
        )
    fname = f"attendance_{from_date.isoformat()}_{to_date.isoformat()}.csv"
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
