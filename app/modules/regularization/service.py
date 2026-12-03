"""Attendance regularization requests."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AttendanceSession, Employee, RegularizationRequest
from app.modules.audit.service import write_audit
from app.modules.notifications import service as notif_service
from app.modules.presence import service as presence_service


async def create_request(
    db: AsyncSession,
    *,
    employee: Employee,
    work_date: date,
    check_in: datetime | None,
    check_out: datetime | None,
    reason: str,
    actor_user_id: UUID,
    month_limit: int = 5,
) -> RegularizationRequest:
    month_start = work_date.replace(day=1)
    if work_date.month == 12:
        month_end = work_date.replace(year=work_date.year + 1, month=1, day=1)
    else:
        month_end = work_date.replace(month=work_date.month + 1, day=1)
    used = await db.scalar(
        select(func.count())
        .select_from(RegularizationRequest)
        .where(
            RegularizationRequest.employee_id == employee.id,
            RegularizationRequest.work_date >= month_start,
            RegularizationRequest.work_date < month_end,
            RegularizationRequest.status.in_(("PENDING", "APPROVED")),
        )
    )
    if int(used or 0) >= month_limit:
        raise HTTPException(status_code=400, detail="Monthly regularization limit reached")

    row = RegularizationRequest(
        employee_id=employee.id,
        organization_id=employee.organization_id,
        work_date=work_date,
        requested_check_in=check_in,
        requested_check_out=check_out,
        reason=reason,
        status="PENDING",
    )
    db.add(row)
    await db.flush()
    await write_audit(
        db,
        organization_id=employee.organization_id,
        actor_user_id=actor_user_id,
        action="regularization.request",
        entity_type="regularization_request",
        entity_id=str(row.id),
    )
    await db.commit()
    await db.refresh(row)
    return row


async def decide(
    db: AsyncSession,
    *,
    row: RegularizationRequest,
    approve: bool,
    actor_user_id: UUID,
    note: str | None,
) -> RegularizationRequest:
    if row.status != "PENDING":
        raise HTTPException(status_code=400, detail="Not pending")
    now = datetime.now(UTC)
    row.approver_id = actor_user_id
    row.decided_at = now
    row.decision_note = note
    emp = await db.get(Employee, row.employee_id)
    if approve:
        row.status = "APPROVED"
        session = await db.scalar(
            select(AttendanceSession).where(
                AttendanceSession.employee_id == row.employee_id,
                AttendanceSession.work_date == row.work_date,
            )
        )
        office_id = emp.primary_office_id if emp else None
        if session is None:
            if office_id is None:
                raise HTTPException(status_code=400, detail="Employee has no office")
            session = AttendanceSession(
                employee_id=row.employee_id,
                office_id=office_id,
                organization_id=row.organization_id,
                work_date=row.work_date,
                check_in_at=row.requested_check_in,
                check_out_at=row.requested_check_out,
                check_in_assurance="LOW",
                check_out_assurance="LOW" if row.requested_check_out else None,
                status="CLOSED" if row.requested_check_out else "OPEN",
                source="REGULARIZED",
                flags=["REGULARIZED"],
            )
            if row.requested_check_in and row.requested_check_out:
                session.total_minutes = int(
                    (row.requested_check_out - row.requested_check_in).total_seconds() // 60
                )
            db.add(session)
            await db.flush()
        else:
            if session.status == "OPEN" and row.requested_check_out:
                await presence_service.close_presence_for_attendance(
                    db, attendance_session_id=session.id
                )
            session.check_in_at = row.requested_check_in or session.check_in_at
            session.check_out_at = row.requested_check_out or session.check_out_at
            session.source = "REGULARIZED"
            session.check_in_assurance = "LOW"
            if row.requested_check_out:
                session.check_out_assurance = "LOW"
                session.status = "CLOSED"
            flags = list(session.flags or [])
            if "REGULARIZED" not in flags:
                flags.append("REGULARIZED")
            session.flags = flags
            if session.check_in_at and session.check_out_at:
                session.total_minutes = int(
                    (session.check_out_at - session.check_in_at).total_seconds() // 60
                )
        row.attendance_session_id = session.id
    else:
        row.status = "REJECTED"
    await write_audit(
        db,
        organization_id=row.organization_id,
        actor_user_id=actor_user_id,
        action="regularization.decide",
        entity_type="regularization_request",
        entity_id=str(row.id),
        after={"status": row.status},
    )
    if emp and emp.user_id:
        await notif_service.notify(
            db,
            user_id=emp.user_id,
            organization_id=row.organization_id,
            kind="regularization.decided",
            title="Regularization decision",
            body=f"Your regularization was {row.status.lower()}",
            data={"regularization_id": str(row.id), "status": row.status},
        )
    await db.commit()
    await db.refresh(row)
    return row


async def cancel(
    db: AsyncSession, *, row: RegularizationRequest
) -> RegularizationRequest:
    if row.status != "PENDING":
        raise HTTPException(status_code=400, detail="Only pending can be cancelled")
    row.status = "CANCELLED"
    await db.commit()
    await db.refresh(row)
    return row
