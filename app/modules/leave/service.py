"""Leave types, policies, ledger, requests."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Employee,
    LeaveLedger,
    LeavePolicy,
    LeaveRequest,
    LeaveType,
)
from app.modules.audit.service import write_audit
from app.modules.leave.ledger import (
    REASON_ACCRUAL,
    REASON_REVERSAL,
    REASON_USAGE,
    derive_balance,
    split_balance,
)
from app.modules.notifications import service as notif_service


async def create_leave_type(
    db: AsyncSession,
    *,
    organization_id: UUID,
    code: str,
    name: str,
    is_paid: bool,
    annual_quota: Decimal | None,
    actor_user_id: UUID,
) -> LeaveType:
    row = LeaveType(
        organization_id=organization_id,
        code=code.upper(),
        name=name,
        is_paid=is_paid,
    )
    db.add(row)
    await db.flush()
    if annual_quota is not None:
        db.add(
            LeavePolicy(
                organization_id=organization_id,
                leave_type_id=row.id,
                applies_to={},
                annual_quota=annual_quota,
                effective_from=date.today(),
            )
        )
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="leave.type_create",
        entity_type="leave_type",
        entity_id=str(row.id),
        after={"code": code, "name": name},
    )
    await db.commit()
    await db.refresh(row)
    return row


async def post_ledger(
    db: AsyncSession,
    *,
    employee_id: UUID,
    leave_type_id: UUID,
    year: int,
    delta: Decimal,
    reason: str,
    ref_id: str | None,
    created_by: UUID | None,
    commit: bool = False,
) -> LeaveLedger:
    if ref_id:
        existing = await db.scalar(
            select(LeaveLedger).where(LeaveLedger.ref_id == ref_id)
        )
        if existing:
            return existing
    row = LeaveLedger(
        employee_id=employee_id,
        leave_type_id=leave_type_id,
        year=year,
        delta=delta,
        reason=reason,
        ref_id=ref_id,
        created_at=datetime.now(UTC),
        created_by=created_by,
    )
    db.add(row)
    await db.flush()
    if commit:
        await db.commit()
        await db.refresh(row)
    return row


async def balance_entries(
    db: AsyncSession, *, employee_id: UUID, leave_type_id: UUID, year: int
) -> list[LeaveLedger]:
    rows = (
        await db.scalars(
            select(LeaveLedger)
            .where(
                LeaveLedger.employee_id == employee_id,
                LeaveLedger.leave_type_id == leave_type_id,
                LeaveLedger.year == year,
            )
            .order_by(LeaveLedger.created_at)
        )
    ).all()
    return list(rows)


async def balance_summary(
    db: AsyncSession, *, employee_id: UUID, leave_type_id: UUID, year: int
) -> dict:
    rows = await balance_entries(
        db, employee_id=employee_id, leave_type_id=leave_type_id, year=year
    )
    entries = [(r.reason, r.delta) for r in rows]
    split = split_balance(entries)
    split["available"] = derive_balance(r.delta for r in rows)
    return split


def count_leave_days(
    from_date: date, to_date: date, *, half_day: bool, weekly_off: set[int] | None = None
) -> Decimal:
    """weekly_off: Python weekday ints (Mon=0)."""
    if to_date < from_date:
        raise HTTPException(status_code=400, detail="Invalid leave date range")
    if half_day:
        return Decimal("0.50")
    offs = weekly_off or {5, 6}
    days = 0
    cur = from_date
    while cur <= to_date:
        if cur.weekday() not in offs:
            days += 1
        cur += timedelta(days=1)
    return Decimal(days).quantize(Decimal("0.01"))


async def create_request(
    db: AsyncSession,
    *,
    employee: Employee,
    leave_type_id: UUID,
    from_date: date,
    to_date: date,
    half_day: bool,
    reason: str | None,
    actor_user_id: UUID,
) -> LeaveRequest:
    lt = await db.get(LeaveType, leave_type_id)
    if lt is None or lt.organization_id != employee.organization_id or not lt.is_active:
        raise HTTPException(status_code=404, detail="Leave type not found")
    days = count_leave_days(from_date, to_date, half_day=half_day)
    if days <= 0:
        raise HTTPException(status_code=400, detail="No leave days in range")
    if lt.max_consecutive_days and days > lt.max_consecutive_days:
        raise HTTPException(status_code=400, detail="Exceeds max consecutive days")

    # overlap check
    overlap = await db.scalar(
        select(LeaveRequest).where(
            LeaveRequest.employee_id == employee.id,
            LeaveRequest.status.in_(("PENDING", "APPROVED")),
            LeaveRequest.from_date <= to_date,
            LeaveRequest.to_date >= from_date,
        )
    )
    if overlap:
        raise HTTPException(status_code=400, detail="Overlapping leave request")

    year = from_date.year
    bal = await balance_summary(
        db, employee_id=employee.id, leave_type_id=leave_type_id, year=year
    )
    if bal["available"] < days:
        raise HTTPException(status_code=400, detail="Insufficient leave balance")

    row = LeaveRequest(
        employee_id=employee.id,
        organization_id=employee.organization_id,
        leave_type_id=leave_type_id,
        from_date=from_date,
        to_date=to_date,
        half_day=half_day,
        days=days,
        reason=reason,
        status="PENDING",
    )
    db.add(row)
    await db.flush()
    await write_audit(
        db,
        organization_id=employee.organization_id,
        actor_user_id=actor_user_id,
        action="leave.request",
        entity_type="leave_request",
        entity_id=str(row.id),
        after={"days": str(days), "from": str(from_date), "to": str(to_date)},
    )
    if employee.reporting_manager_id:
        mgr = await db.get(Employee, employee.reporting_manager_id)
        if mgr and mgr.user_id:
            await notif_service.notify(
                db,
                user_id=mgr.user_id,
                organization_id=employee.organization_id,
                kind="leave.requested",
                title="Leave request",
                body=f"{employee.full_name} requested {days} day(s) leave",
                data={"leave_request_id": str(row.id)},
            )
    await db.commit()
    await db.refresh(row)
    return row


async def decide_request(
    db: AsyncSession,
    *,
    row: LeaveRequest,
    approve: bool,
    actor_user_id: UUID,
    note: str | None,
) -> LeaveRequest:
    if row.status != "PENDING":
        raise HTTPException(status_code=400, detail="Request not pending")
    now = datetime.now(UTC)
    row.approver_id = actor_user_id
    row.decided_at = now
    row.decision_note = note
    emp = await db.get(Employee, row.employee_id)
    if approve:
        row.status = "APPROVED"
        await post_ledger(
            db,
            employee_id=row.employee_id,
            leave_type_id=row.leave_type_id,
            year=row.from_date.year,
            delta=-Decimal(row.days),
            reason=REASON_USAGE,
            ref_id=f"usage:{row.id}",
            created_by=actor_user_id,
        )
    else:
        row.status = "REJECTED"
    await write_audit(
        db,
        organization_id=row.organization_id,
        actor_user_id=actor_user_id,
        action="leave.approve" if approve else "leave.reject",
        entity_type="leave_request",
        entity_id=str(row.id),
        after={"status": row.status},
    )
    if emp and emp.user_id:
        await notif_service.notify(
            db,
            user_id=emp.user_id,
            organization_id=row.organization_id,
            kind="leave.decided",
            title="Leave decision",
            body=f"Your leave request was {row.status.lower()}",
            data={"leave_request_id": str(row.id), "status": row.status},
        )
    await db.commit()
    await db.refresh(row)
    return row


async def cancel_request(
    db: AsyncSession, *, row: LeaveRequest, actor_user_id: UUID
) -> LeaveRequest:
    if row.status == "CANCELLED":
        return row
    if row.status == "APPROVED":
        await post_ledger(
            db,
            employee_id=row.employee_id,
            leave_type_id=row.leave_type_id,
            year=row.from_date.year,
            delta=Decimal(row.days),
            reason=REASON_REVERSAL,
            ref_id=f"reversal:{row.id}",
            created_by=actor_user_id,
        )
    elif row.status not in {"PENDING", "DRAFT"}:
        raise HTTPException(status_code=400, detail="Cannot cancel")
    row.status = "CANCELLED"
    await db.commit()
    await db.refresh(row)
    return row


async def monthly_accrual(
    db: AsyncSession, *, organization_id: UUID, year: int, month: int
) -> int:
    """Idempotent monthly accrual: quota/12 per active policy."""
    policies = (
        await db.scalars(
            select(LeavePolicy).where(LeavePolicy.organization_id == organization_id)
        )
    ).all()
    emps = (
        await db.scalars(
            select(Employee).where(
                Employee.organization_id == organization_id,
                Employee.deleted_at.is_(None),
                Employee.employment_status.in_(("active", "probation", "confirmed")),
            )
        )
    ).all()
    count = 0
    for policy in policies:
        monthly = (Decimal(policy.annual_quota) / Decimal(12)).quantize(Decimal("0.01"))
        if monthly <= 0:
            continue
        for emp in emps:
            ref = f"accrual:{year}:{month:02d}:{emp.id}:{policy.leave_type_id}"
            before = await db.scalar(select(LeaveLedger).where(LeaveLedger.ref_id == ref))
            if before:
                continue
            await post_ledger(
                db,
                employee_id=emp.id,
                leave_type_id=policy.leave_type_id,
                year=year,
                delta=monthly,
                reason=REASON_ACCRUAL,
                ref_id=ref,
                created_by=None,
            )
            count += 1
    await db.commit()
    return count
