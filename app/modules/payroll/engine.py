"""Deterministic payroll calculation — Decimal only, pure functions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

TWOPLACES = Decimal("0.01")
ZERO = Decimal("0.00")


def q(amount: Decimal | int | str) -> Decimal:
    return Decimal(amount).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ComponentDef:
    id: UUID
    code: str
    name: str
    kind: str  # EARNING | DEDUCTION | EMPLOYER_CONTRIBUTION
    calc_type: str  # FIXED | PERCENT_OF | ATTENDANCE_RATE | MANUAL
    base_component_id: UUID | None
    percent: Decimal | None
    amount: Decimal | None  # from revision item / default
    prorate: bool
    sort_order: int


@dataclass
class Segment:
    revision_id: UUID
    start: date
    end: date
    days: int
    components: list[ComponentDef]


@dataclass
class AttendanceInputs:
    calendar_days: int
    weekly_off_days: int
    holiday_days: int
    working_days: int
    present_days: Decimal
    paid_leave_days: Decimal
    unpaid_leave_days: Decimal
    absent_days: Decimal
    basis_days: Decimal
    basis_mode: str = "CALENDAR_DAYS"
    overtime_minutes: int = 0
    overtime_units: Decimal = ZERO  # hours or rate units
    manual_amounts: dict[UUID, Decimal] = field(default_factory=dict)
    loan_emi: Decimal = ZERO
    reimbursement_total: Decimal = ZERO
    adjustment_total: Decimal = ZERO
    # Flexible wages (daily/hourly/shift) — when set, adds FLEX_WAGE earning
    wage_model: str = "monthly"
    wage_rate: Decimal = ZERO
    hours_worked: Decimal = ZERO
    shifts_worked: Decimal = ZERO
    tip_total: Decimal = ZERO


@dataclass
class LineResult:
    component_id: UUID | None
    code: str
    name: str
    kind: str
    amount: Decimal
    snapshot: dict[str, Any]


@dataclass
class EmployeeCalcResult:
    paid_days: Decimal
    lop_days: Decimal
    gross: Decimal
    total_deductions: Decimal
    employer_contrib: Decimal
    net: Decimal
    lines: list[LineResult]
    exceptions: list[str]
    inputs_snapshot: dict[str, Any]


def topo_sort(components: list[ComponentDef]) -> list[ComponentDef]:
    by_id = {c.id: c for c in components}
    visiting: set[UUID] = set()
    done: set[UUID] = set()
    order: list[ComponentDef] = []

    def visit(c: ComponentDef) -> None:
        if c.id in done:
            return
        if c.id in visiting:
            raise ValueError(f"Cycle in salary components at {c.code}")
        visiting.add(c.id)
        if c.base_component_id and c.base_component_id in by_id:
            visit(by_id[c.base_component_id])
        visiting.remove(c.id)
        done.add(c.id)
        order.append(c)

    for c in sorted(components, key=lambda x: x.sort_order):
        visit(c)
    return order


def compute_paid_days(att: AttendanceInputs) -> tuple[Decimal, Decimal]:
    lop = q(att.unpaid_leave_days + att.absent_days)
    paid = q(att.basis_days - lop)
    if paid < ZERO:
        paid = ZERO
    return paid, lop


def calc_component_amount(
    c: ComponentDef,
    *,
    amounts: dict[UUID, Decimal],
    paid_days: Decimal,
    basis_days: Decimal,
    att: AttendanceInputs,
) -> Decimal:
    if c.calc_type == "FIXED":
        amt = q(c.amount or ZERO)
    elif c.calc_type == "PERCENT_OF":
        if not c.base_component_id or c.base_component_id not in amounts:
            raise ValueError(f"Missing base for PERCENT_OF {c.code}")
        pct = Decimal(c.percent or ZERO)
        amt = q(amounts[c.base_component_id] * pct / Decimal("100"))
    elif c.calc_type == "ATTENDANCE_RATE":
        rate = q(c.amount or ZERO)
        units = att.overtime_units
        if units == ZERO and att.overtime_minutes:
            units = q(Decimal(att.overtime_minutes) / Decimal(60))
        amt = q(rate * units)
    elif c.calc_type == "MANUAL":
        amt = q(att.manual_amounts.get(c.id, c.amount or ZERO))
    else:
        raise ValueError(f"Unknown calc_type {c.calc_type}")

    if c.prorate and basis_days > 0:
        amt = q(amt * paid_days / basis_days)
    return amt


def calc_segment(
    segment: Segment,
    *,
    paid_days: Decimal,
    basis_days: Decimal,
    att: AttendanceInputs,
    weight: Decimal,
) -> list[LineResult]:
    """weight = segment_days / period_days for mid-month revision split."""
    ordered = topo_sort(segment.components)
    amounts: dict[UUID, Decimal] = {}
    lines: list[LineResult] = []
    for c in ordered:
        # Store unweighted amounts so PERCENT_OF bases are not double-weighted.
        raw = calc_component_amount(
            c, amounts=amounts, paid_days=paid_days, basis_days=basis_days, att=att
        )
        amounts[c.id] = raw
        amt = q(raw * weight)
        lines.append(
            LineResult(
                component_id=c.id,
                code=c.code,
                name=c.name,
                kind=c.kind,
                amount=amt,
                snapshot={
                    "code": c.code,
                    "calc_type": c.calc_type,
                    "revision_id": str(segment.revision_id),
                    "weight": str(weight),
                },
            )
        )
    return lines


def merge_lines(lines: list[LineResult]) -> list[LineResult]:
    """Sum amounts for same component across segments."""
    bucket: dict[tuple[UUID | None, str], LineResult] = {}
    for line in lines:
        key = (line.component_id, line.code)
        if key not in bucket:
            bucket[key] = LineResult(
                component_id=line.component_id,
                code=line.code,
                name=line.name,
                kind=line.kind,
                amount=line.amount,
                snapshot=dict(line.snapshot),
            )
        else:
            bucket[key].amount = q(bucket[key].amount + line.amount)
    return list(bucket.values())


def calculate_employee(
    *,
    segments: list[Segment],
    att: AttendanceInputs,
    period_days: int,
) -> EmployeeCalcResult:
    exceptions: list[str] = []
    if not segments:
        exceptions.append("missing_salary_revision")
        return EmployeeCalcResult(
            paid_days=ZERO,
            lop_days=ZERO,
            gross=ZERO,
            total_deductions=ZERO,
            employer_contrib=ZERO,
            net=ZERO,
            lines=[],
            exceptions=exceptions,
            inputs_snapshot={},
        )

    paid_days, lop_days = compute_paid_days(att)
    all_lines: list[LineResult] = []
    for seg in segments:
        # Keep full precision; quantize only final line amounts.
        weight = (
            Decimal(seg.days) / Decimal(period_days)
            if period_days > 0
            else Decimal("1")
        )
        all_lines.extend(
            calc_segment(
                seg, paid_days=paid_days, basis_days=att.basis_days, att=att, weight=weight
            )
        )
    lines = merge_lines(all_lines)

    if att.wage_model in {"daily", "hourly", "shift"} and att.wage_rate > ZERO:
        from app.modules.wages.router import compute_flexible_earning

        flex = compute_flexible_earning(
            wage_model=att.wage_model,
            wage_rate=att.wage_rate,
            present_days=att.present_days,
            hours_worked=att.hours_worked,
            shifts_worked=att.shifts_worked or att.present_days,
        )
        if flex > ZERO:
            lines.append(
                LineResult(
                    component_id=None,
                    code="FLEX_WAGE",
                    name=f"{att.wage_model.title()} wage",
                    kind="EARNING",
                    amount=q(flex),
                    snapshot={
                        "source": "flexible_wage",
                        "wage_model": att.wage_model,
                        "wage_rate": str(att.wage_rate),
                    },
                )
            )
    if att.tip_total > ZERO:
        lines.append(
            LineResult(
                component_id=None,
                code="TIPS",
                name="Tips / commission",
                kind="EARNING",
                amount=q(att.tip_total),
                snapshot={"source": "tips"},
            )
        )
    if att.reimbursement_total > ZERO:
        lines.append(
            LineResult(
                component_id=None,
                code="REIMBURSEMENT",
                name="Reimbursement",
                kind="EARNING",
                amount=q(att.reimbursement_total),
                snapshot={"source": "reimbursement"},
            )
        )
    if att.adjustment_total != ZERO:
        kind = "EARNING" if att.adjustment_total > ZERO else "DEDUCTION"
        lines.append(
            LineResult(
                component_id=None,
                code="ADJUSTMENT",
                name="Payroll adjustment",
                kind=kind,
                amount=q(abs(att.adjustment_total)),
                snapshot={"source": "adjustment"},
            )
        )
    if att.loan_emi > ZERO:
        lines.append(
            LineResult(
                component_id=None,
                code="LOAN_EMI",
                name="Loan / advance EMI",
                kind="DEDUCTION",
                amount=q(att.loan_emi),
                snapshot={"source": "loan"},
            )
        )

    gross = q(sum((ln.amount for ln in lines if ln.kind == "EARNING"), ZERO))
    deductions = q(sum((ln.amount for ln in lines if ln.kind == "DEDUCTION"), ZERO))
    employer = q(
        sum((ln.amount for ln in lines if ln.kind == "EMPLOYER_CONTRIBUTION"), ZERO)
    )
    net = q(gross - deductions)
    if net < ZERO:
        exceptions.append("negative_net")
        net = ZERO

    snapshot = {
        "calendar_days": att.calendar_days,
        "basis_days": str(att.basis_days),
        "basis_mode": att.basis_mode,
        "present_days": str(att.present_days),
        "paid_leave_days": str(att.paid_leave_days),
        "unpaid_leave_days": str(att.unpaid_leave_days),
        "absent_days": str(att.absent_days),
        "paid_days": str(paid_days),
        "lop_days": str(lop_days),
        "segments": [
            {
                "revision_id": str(s.revision_id),
                "start": s.start.isoformat(),
                "end": s.end.isoformat(),
                "days": s.days,
            }
            for s in segments
        ],
    }
    return EmployeeCalcResult(
        paid_days=paid_days,
        lop_days=lop_days,
        gross=gross,
        total_deductions=deductions,
        employer_contrib=employer,
        net=net,
        lines=lines,
        exceptions=exceptions,
        inputs_snapshot=snapshot,
    )


def revision_segments(
    revisions: list[tuple[UUID, date, date | None, list[ComponentDef]]],
    period_start: date,
    period_end: date,
) -> list[Segment]:
    """Build day-weighted segments for mid-month revision splits."""
    # revisions: (id, effective_from, effective_to, components) sorted by effective_from
    active = [
        r
        for r in revisions
        if r[1] <= period_end and (r[2] is None or r[2] >= period_start)
    ]
    if not active:
        return []
    active.sort(key=lambda x: x[1])
    cuts = {period_start, period_end + timedelta(days=1)}
    for _rid, ef, et, _comps in active:
        if period_start < ef <= period_end:
            cuts.add(ef)
        if et and period_start <= et < period_end:
            cuts.add(et + timedelta(days=1))
    points = sorted(cuts)
    segs: list[Segment] = []
    for i in range(len(points) - 1):
        start = points[i]
        end = points[i + 1] - timedelta(days=1)
        if end < start:
            continue
        # pick latest revision effective on start
        chosen = None
        for rev in active:
            if rev[1] <= start and (rev[2] is None or rev[2] >= start):
                chosen = rev
        if chosen is None:
            continue
        days = (end - start).days + 1
        segs.append(
            Segment(
                revision_id=chosen[0],
                start=start,
                end=end,
                days=days,
                components=chosen[3],
            )
        )
    return segs
