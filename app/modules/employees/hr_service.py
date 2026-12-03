"""Transfers, offboarding, onboarding checklist, assignment-by-date."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ConsentRecord,
    Employee,
    EmployeeDevice,
    EmployeeHistory,
    EmployeeOfficeAssignment,
    User,
)
from app.modules.audit.service import write_audit


async def resolve_office_assignment(
    db: AsyncSession, *, employee_id: UUID, on_date: date
) -> EmployeeOfficeAssignment | None:
    rows = (
        await db.scalars(
            select(EmployeeOfficeAssignment)
            .where(
                EmployeeOfficeAssignment.employee_id == employee_id,
                EmployeeOfficeAssignment.effective_from <= on_date,
                (EmployeeOfficeAssignment.effective_to.is_(None))
                | (EmployeeOfficeAssignment.effective_to >= on_date),
            )
            .order_by(EmployeeOfficeAssignment.effective_from.desc())
        )
    ).all()
    primary = next((r for r in rows if r.kind == "PRIMARY"), None)
    return primary or (rows[0] if rows else None)


async def transfer_office(
    db: AsyncSession,
    *,
    employee: Employee,
    new_office_id: UUID,
    effective_from: date,
    actor_user_id: UUID,
    reason: str | None,
    shift_id: UUID | None = None,
) -> EmployeeOfficeAssignment:
    current = await resolve_office_assignment(
        db, employee_id=employee.id, on_date=effective_from
    )
    if current and current.kind == "PRIMARY" and current.office_id == new_office_id:
        raise HTTPException(status_code=400, detail="Already assigned to this office")

    # close open PRIMARY assignments ending the day before
    open_rows = (
        await db.scalars(
            select(EmployeeOfficeAssignment).where(
                EmployeeOfficeAssignment.employee_id == employee.id,
                EmployeeOfficeAssignment.kind == "PRIMARY",
                EmployeeOfficeAssignment.effective_to.is_(None),
            )
        )
    ).all()
    day_before = effective_from - timedelta(days=1)
    for row in open_rows:
        if row.effective_from <= day_before:
            row.effective_to = day_before
        else:
            # future assignment starting after transfer — leave as-is or end same day
            row.effective_to = row.effective_from

    new_row = EmployeeOfficeAssignment(
        employee_id=employee.id,
        office_id=new_office_id,
        kind="PRIMARY",
        effective_from=effective_from,
        effective_to=None,
        shift_id=shift_id,
    )
    db.add(new_row)
    if effective_from <= date.today():
        old_office = str(employee.primary_office_id) if employee.primary_office_id else None
        employee.primary_office_id = new_office_id
        db.add(
            EmployeeHistory(
                employee_id=employee.id,
                change_type="office_transfer",
                old_value={"primary_office_id": old_office},
                new_value={"primary_office_id": str(new_office_id)},
                effective_date=effective_from,
                reason=reason,
                changed_by=actor_user_id,
                created_at=datetime.now(UTC),
            )
        )
    await write_audit(
        db,
        organization_id=employee.organization_id,
        actor_user_id=actor_user_id,
        action="employees.transfer",
        entity_type="employee",
        entity_id=str(employee.id),
        after={"office_id": str(new_office_id), "effective_from": str(effective_from)},
    )
    await db.commit()
    await db.refresh(new_row)
    return new_row


async def offboard(
    db: AsyncSession,
    *,
    employee: Employee,
    exit_date: date,
    actor_user_id: UUID,
    reason: str | None,
) -> Employee:
    employee.employment_status = "exited"
    employee.exit_date = exit_date
    await db.execute(
        update(EmployeeDevice)
        .where(
            EmployeeDevice.employee_id == employee.id,
            EmployeeDevice.status == "ACTIVE",
        )
        .values(status="REVOKED", revoked_at=datetime.now(UTC))
    )
    if employee.user_id:
        user = await db.get(User, employee.user_id)
        if user:
            user.status = "disabled"
            user.token_version = (user.token_version or 0) + 1
    db.add(
        EmployeeHistory(
            employee_id=employee.id,
            change_type="offboard",
            old_value={"employment_status": "active"},
            new_value={"employment_status": "exited", "exit_date": str(exit_date)},
            effective_date=exit_date,
            reason=reason,
            changed_by=actor_user_id,
            created_at=datetime.now(UTC),
        )
    )
    await write_audit(
        db,
        organization_id=employee.organization_id,
        actor_user_id=actor_user_id,
        action="employees.offboard",
        entity_type="employee",
        entity_id=str(employee.id),
        after={"exit_date": str(exit_date)},
    )
    await db.commit()
    await db.refresh(employee)
    return employee


async def onboarding_checklist(db: AsyncSession, *, employee: Employee) -> dict:
    device = await db.scalar(
        select(EmployeeDevice).where(
            EmployeeDevice.employee_id == employee.id,
            EmployeeDevice.status == "ACTIVE",
        )
    )
    privacy = await db.scalar(
        select(ConsentRecord).where(
            ConsentRecord.employee_id == employee.id,
            ConsentRecord.consent_type == "privacy",
        )
    )
    monitoring = await db.scalar(
        select(ConsentRecord).where(
            ConsentRecord.employee_id == employee.id,
            ConsentRecord.consent_type == "monitoring",
        )
    )
    assignment = await resolve_office_assignment(
        db, employee_id=employee.id, on_date=date.today()
    )
    items = {
        "documents_verified": False,  # Phase 4 stub until documents module
        "bank_details": bool(employee.bank_details_enc),
        "device_enrolled": device is not None,
        "consent_privacy": privacy is not None,
        "consent_monitoring": monitoring is not None,
        "office_assigned": assignment is not None or employee.primary_office_id is not None,
        "shift_assigned": bool(assignment and assignment.shift_id),
    }
    done = sum(1 for v in items.values() if v)
    return {
        "items": items,
        "completed": done,
        "total": len(items),
        "progress": round(done / len(items), 2) if items else 0.0,
    }
