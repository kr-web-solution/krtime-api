"""Payroll periods, runs, calculation, transitions."""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AttendanceSession,
    Employee,
    EmployeeLoan,
    EmployeeSalaryItem,
    EmployeeSalaryRevision,
    LeaveRequest,
    LoanRepayment,
    OvertimeRequest,
    PayrollLine,
    PayrollPeriod,
    PayrollRun,
    PayrollRunEmployee,
    RegularizationRequest,
    Reimbursement,
    SalaryComponent,
)
from app.modules.audit.service import write_audit
from app.modules.payroll.engine import (
    ZERO,
    AttendanceInputs,
    ComponentDef,
    calculate_employee,
    q,
    revision_segments,
)


async def create_period(
    db: AsyncSession,
    *,
    organization_id: UUID,
    year: int,
    month: int,
    office_id: UUID | None,
    actor_user_id: UUID,
) -> PayrollPeriod:
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    row = PayrollPeriod(
        organization_id=organization_id,
        office_id=office_id,
        year=year,
        month=month,
        start_date=start,
        end_date=end,
        status="OPEN",
    )
    db.add(row)
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="payroll.period_create",
        entity_type="payroll_period",
        entity_id="pending",
        after={"year": year, "month": month},
    )
    await db.commit()
    await db.refresh(row)
    return row


async def create_run(
    db: AsyncSession,
    *,
    period: PayrollPeriod,
    dry_run: bool,
    actor_user_id: UUID,
) -> PayrollRun:
    if period.locked and not dry_run:
        raise HTTPException(status_code=400, detail="Period locked")
    last = await db.scalar(
        select(PayrollRun.run_no)
        .where(PayrollRun.period_id == period.id)
        .order_by(PayrollRun.run_no.desc())
        .limit(1)
    )
    run = PayrollRun(
        period_id=period.id,
        organization_id=period.organization_id,
        run_no=int(last or 0) + 1,
        status="DRAFT",
        dry_run=dry_run,
        prepared_by=actor_user_id,
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return run


async def _component_defs_for_revision(
    db: AsyncSession, revision_id: UUID
) -> list[ComponentDef]:
    items = (
        await db.scalars(
            select(EmployeeSalaryItem).where(
                EmployeeSalaryItem.revision_id == revision_id
            )
        )
    ).all()
    defs: list[ComponentDef] = []
    for it in items:
        comp = await db.get(SalaryComponent, it.component_id)
        if comp is None or not comp.is_active:
            continue
        defs.append(
            ComponentDef(
                id=comp.id,
                code=comp.code,
                name=comp.name,
                kind=comp.kind,
                calc_type=comp.calc_type,
                base_component_id=comp.base_component_id,
                percent=it.percent if it.percent is not None else comp.percent,
                amount=it.amount if it.amount is not None else comp.default_amount,
                prorate=comp.prorate,
                sort_order=comp.sort_order,
            )
        )
    return defs


async def _build_attendance_inputs(
    db: AsyncSession,
    *,
    employee: Employee,
    period: PayrollPeriod,
) -> tuple[AttendanceInputs, list[str]]:
    exceptions: list[str] = []
    days = (period.end_date - period.start_date).days + 1
    sessions = (
        await db.scalars(
            select(AttendanceSession).where(
                AttendanceSession.employee_id == employee.id,
                AttendanceSession.work_date >= period.start_date,
                AttendanceSession.work_date <= period.end_date,
            )
        )
    ).all()
    open_sess = [s for s in sessions if s.status == "OPEN"]
    if open_sess:
        exceptions.append("open_attendance_session")
    present = Decimal("0")
    for s in sessions:
        if s.status in {"CLOSED", "CORRECTED", "AUTO_CLOSED"} or s.check_in_at:
            mins = s.total_minutes or 0
            if mins >= 240:
                present += Decimal("1")
            elif mins >= 120:
                present += Decimal("0.5")
            elif s.check_in_at:
                present += Decimal("1")

    pending_leave = await db.scalar(
        select(LeaveRequest.id).where(
            LeaveRequest.employee_id == employee.id,
            LeaveRequest.status == "PENDING",
            LeaveRequest.from_date <= period.end_date,
            LeaveRequest.to_date >= period.start_date,
        )
    )
    if pending_leave:
        exceptions.append("pending_leave_request")

    pending_reg = await db.scalar(
        select(RegularizationRequest.id).where(
            RegularizationRequest.employee_id == employee.id,
            RegularizationRequest.status == "PENDING",
            RegularizationRequest.work_date >= period.start_date,
            RegularizationRequest.work_date <= period.end_date,
        )
    )
    if pending_reg:
        exceptions.append("unresolved_regularization")

    paid_leave = await db.scalars(
        select(LeaveRequest).where(
            LeaveRequest.employee_id == employee.id,
            LeaveRequest.status == "APPROVED",
            LeaveRequest.from_date <= period.end_date,
            LeaveRequest.to_date >= period.start_date,
        )
    )
    paid_leave_days = Decimal("0")
    unpaid_leave_days = Decimal("0")
    for lr in paid_leave:
        # simplistic: count overlap days as paid if leave type paid — use days field prorated
        paid_leave_days += Decimal(lr.days)

    ot = await db.scalars(
        select(OvertimeRequest).where(
            OvertimeRequest.employee_id == employee.id,
            OvertimeRequest.status == "APPROVED",
            OvertimeRequest.work_date >= period.start_date,
            OvertimeRequest.work_date <= period.end_date,
        )
    )
    ot_mins = sum(o.minutes for o in ot)

    loans = (
        await db.scalars(
            select(EmployeeLoan).where(
                EmployeeLoan.employee_id == employee.id,
                EmployeeLoan.status == "ACTIVE",
            )
        )
    ).all()
    loan_emi = q(sum((ln.emi for ln in loans), ZERO))

    reimb = (
        await db.scalars(
            select(Reimbursement).where(
                Reimbursement.employee_id == employee.id,
                Reimbursement.status == "APPROVED",
                Reimbursement.paid_in_run_id.is_(None),
            )
        )
    ).all()
    reimb_total = q(sum((r.amount for r in reimb), ZERO))

    if not employee.bank_details_enc:
        exceptions.append("missing_bank_details")

    basis = Decimal(days)
    absent = q(basis - present - paid_leave_days)
    if absent < ZERO:
        absent = ZERO

    tip_total = ZERO
    try:
        from app.models.workforce import TipLine, TipPool

        tip_rows = (
            await db.execute(
                select(TipLine)
                .join(TipPool, TipPool.id == TipLine.tip_pool_id)
                .where(
                    TipLine.employee_id == employee.id,
                    TipPool.status == "DISTRIBUTED",
                    TipPool.work_date >= period.start_date,
                    TipPool.work_date <= period.end_date,
                )
            )
        ).scalars().all()
        tip_total = q(sum((t.amount for t in tip_rows), ZERO))
    except Exception:  # noqa: BLE001
        tip_total = ZERO

    hours_worked = q(
        Decimal(sum(int(s.total_minutes or 0) for s in sessions)) / Decimal(60)
    )

    att = AttendanceInputs(
        calendar_days=days,
        weekly_off_days=0,
        holiday_days=0,
        working_days=days,
        present_days=q(present),
        paid_leave_days=q(paid_leave_days),
        unpaid_leave_days=q(unpaid_leave_days),
        absent_days=absent,
        basis_days=basis,
        overtime_minutes=ot_mins,
        loan_emi=loan_emi,
        reimbursement_total=reimb_total,
        wage_model=getattr(employee, "wage_model", None) or "monthly",
        wage_rate=q(getattr(employee, "wage_rate", None) or ZERO),
        hours_worked=hours_worked,
        shifts_worked=q(present),
        tip_total=tip_total,
    )
    return att, exceptions


async def calculate_run(
    db: AsyncSession, *, run: PayrollRun, actor_user_id: UUID
) -> PayrollRun:
    if run.status not in {"DRAFT", "CALCULATED", "REJECTED"}:
        raise HTTPException(status_code=400, detail="Cannot recalculate in this status")
    if run.status in {"FINALIZED", "PAID"}:
        raise HTTPException(status_code=400, detail="Finalized payroll is immutable")
    period = await db.get(PayrollPeriod, run.period_id)
    if period is None:
        raise HTTPException(status_code=404, detail="Period not found")
    if period.locked and not run.dry_run:
        raise HTTPException(status_code=400, detail="Period is locked")

    # clear previous lines
    old_emps = (
        await db.scalars(
            select(PayrollRunEmployee).where(PayrollRunEmployee.run_id == run.id)
        )
    ).all()
    for oe in old_emps:
        await db.execute(delete(PayrollLine).where(PayrollLine.run_employee_id == oe.id))
        await db.delete(oe)
    await db.flush()

    emps = (
        await db.scalars(
            select(Employee).where(
                Employee.organization_id == run.organization_id,
                Employee.deleted_at.is_(None),
                Employee.employment_status.in_(
                    ("active", "probation", "confirmed", "notice_period")
                ),
            )
        )
    ).all()

    total_gross = ZERO
    total_net = ZERO
    total_ded = ZERO
    period_days = (period.end_date - period.start_date).days + 1

    for emp in emps:
        revisions = (
            await db.scalars(
                select(EmployeeSalaryRevision)
                .where(
                    EmployeeSalaryRevision.employee_id == emp.id,
                    EmployeeSalaryRevision.status == "APPROVED",
                    EmployeeSalaryRevision.effective_from <= period.end_date,
                )
                .order_by(EmployeeSalaryRevision.effective_from)
            )
        ).all()
        rev_tuples = []
        for rev in revisions:
            comps = await _component_defs_for_revision(db, rev.id)
            rev_tuples.append((rev.id, rev.effective_from, rev.effective_to, comps))
        segs = revision_segments(rev_tuples, period.start_date, period.end_date)
        att, excs = await _build_attendance_inputs(db, employee=emp, period=period)
        if not segs:
            excs.append("missing_salary_revision")
        result = calculate_employee(
            segments=segs, att=att, period_days=period_days
        )
        result.exceptions.extend(excs)
        status = "EXCEPTION" if result.exceptions else "OK"
        pre = PayrollRunEmployee(
            run_id=run.id,
            employee_id=emp.id,
            inputs_snapshot=result.inputs_snapshot,
            paid_days=result.paid_days,
            lop_days=result.lop_days,
            gross=result.gross,
            total_deductions=result.total_deductions,
            employer_contrib=result.employer_contrib,
            net=result.net,
            status=status,
            exceptions=result.exceptions,
        )
        db.add(pre)
        await db.flush()
        for ln in result.lines:
            db.add(
                PayrollLine(
                    run_employee_id=pre.id,
                    component_id=ln.component_id,
                    component_snapshot=ln.snapshot,
                    kind=ln.kind,
                    amount=ln.amount,
                )
            )
        total_gross = q(total_gross + result.gross)
        total_ded = q(total_ded + result.total_deductions)
        total_net = q(total_net + result.net)

    run.status = "CALCULATED"
    run.totals = {
        "gross": str(total_gross),
        "deductions": str(total_ded),
        "net": str(total_net),
        "employees": len(emps),
    }
    run.version = (run.version or 1) + 1
    run.prepared_by = actor_user_id
    await write_audit(
        db,
        organization_id=run.organization_id,
        actor_user_id=actor_user_id,
        action="payroll.calculate",
        entity_type="payroll_run",
        entity_id=str(run.id),
        after=run.totals,
    )
    await db.commit()
    await db.refresh(run)
    return run


async def transition_run(
    db: AsyncSession,
    *,
    run: PayrollRun,
    action: str,
    actor_user_id: UUID,
    note: str | None = None,
) -> PayrollRun:
    """State transitions with separation of duties."""
    mapping = {
        "submit_review": ("CALCULATED", "UNDER_REVIEW"),
        "approve": ("UNDER_REVIEW", "APPROVED"),
        "reject": ("UNDER_REVIEW", "REJECTED"),
        "finalize": ("APPROVED", "FINALIZED"),
        "mark_paid": ("FINALIZED", "PAID"),
        "cancel": ("DRAFT", "CANCELLED"),
    }
    if action not in mapping and action != "cancel_calculated":
        raise HTTPException(status_code=400, detail="Unknown action")
    if action == "cancel_calculated":
        if run.status not in {"CALCULATED", "DRAFT"}:
            raise HTTPException(status_code=400, detail="Cannot cancel")
        run.status = "CANCELLED"
    else:
        need, nxt = mapping[action]
        if run.status != need:
            raise HTTPException(
                status_code=400, detail=f"Need status {need}, have {run.status}"
            )
        if action == "approve":
            if run.prepared_by == actor_user_id:
                raise HTTPException(
                    status_code=403,
                    detail="Preparer cannot approve (separation of duties)",
                )
            run.approved_by = actor_user_id
        if action == "submit_review":
            run.reviewed_by = actor_user_id
        if action == "finalize":
            if run.dry_run:
                raise HTTPException(status_code=400, detail="Cannot finalize dry run")
            # Preparer ≠ finalize (SOD). Approver may finalize.
            if run.prepared_by == actor_user_id:
                raise HTTPException(
                    status_code=403, detail="Preparer cannot finalize"
                )
            period = await db.get(PayrollPeriod, run.period_id)
            if period:
                period.locked = True
                period.status = "LOCKED"
            run.finalized_by = actor_user_id
            run.finalized_at = datetime.now(UTC)
            # schedule loan repayments
            emps = (
                await db.scalars(
                    select(PayrollRunEmployee).where(PayrollRunEmployee.run_id == run.id)
                )
            ).all()
            for pre in emps:
                loans = (
                    await db.scalars(
                        select(EmployeeLoan).where(
                            EmployeeLoan.employee_id == pre.employee_id,
                            EmployeeLoan.status == "ACTIVE",
                        )
                    )
                ).all()
                for loan in loans:
                    db.add(
                        LoanRepayment(
                            loan_id=loan.id,
                            period_id=run.period_id,
                            amount=loan.emi,
                            status="DEDUCTED",
                        )
                    )
                # mark reimbursements paid
                reimbs = (
                    await db.scalars(
                        select(Reimbursement).where(
                            Reimbursement.employee_id == pre.employee_id,
                            Reimbursement.status == "APPROVED",
                            Reimbursement.paid_in_run_id.is_(None),
                        )
                    )
                ).all()
                for r in reimbs:
                    r.paid_in_run_id = run.id
                    r.status = "PAID"
        if action == "mark_paid":
            run.paid_at = datetime.now(UTC)
        if action == "reject":
            run.status = "REJECTED"
            await write_audit(
                db,
                organization_id=run.organization_id,
                actor_user_id=actor_user_id,
                action=f"payroll.{action}",
                entity_type="payroll_run",
                entity_id=str(run.id),
                after={"note": note},
            )
            await db.commit()
            await db.refresh(run)
            return run
        run.status = nxt

    await write_audit(
        db,
        organization_id=run.organization_id,
        actor_user_id=actor_user_id,
        action=f"payroll.{action}",
        entity_type="payroll_run",
        entity_id=str(run.id),
        after={"status": run.status, "note": note},
    )
    await db.commit()
    await db.refresh(run)
    return run


def bank_export_csv(rows: list[PayrollRunEmployee], employees: dict[UUID, Employee]) -> str:
    lines = ["employee_code,full_name,net_amount,currency"]
    for r in rows:
        emp = employees.get(r.employee_id)
        code = emp.employee_code if emp else str(r.employee_id)
        name = emp.full_name if emp else ""
        lines.append(f"{code},{name},{r.net},INR")
    return "\n".join(lines) + "\n"
