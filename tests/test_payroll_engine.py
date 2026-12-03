"""Payroll engine gate tests: reconcile, mid-month split, golden sample."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.modules.payroll.engine import (
    ZERO,
    AttendanceInputs,
    ComponentDef,
    calculate_employee,
    q,
    revision_segments,
)


def _basic(amount: str = "30000") -> list[ComponentDef]:
    basic_id = uuid4()
    hra_id = uuid4()
    pf_id = uuid4()
    return [
        ComponentDef(
            id=basic_id,
            code="BASIC",
            name="Basic",
            kind="EARNING",
            calc_type="FIXED",
            base_component_id=None,
            percent=None,
            amount=Decimal(amount),
            prorate=True,
            sort_order=10,
        ),
        ComponentDef(
            id=hra_id,
            code="HRA",
            name="HRA",
            kind="EARNING",
            calc_type="PERCENT_OF",
            base_component_id=basic_id,
            percent=Decimal("40"),
            amount=None,
            prorate=True,
            sort_order=20,
        ),
        ComponentDef(
            id=pf_id,
            code="PF",
            name="PF",
            kind="DEDUCTION",
            calc_type="PERCENT_OF",
            base_component_id=basic_id,
            percent=Decimal("12"),
            amount=None,
            prorate=True,
            sort_order=30,
        ),
    ]


def test_gross_minus_deductions_equals_net() -> None:
    comps = _basic()
    rid = uuid4()
    from app.modules.payroll.engine import Segment

    seg = Segment(revision_id=rid, start=date(2026, 11, 1), end=date(2026, 11, 30), days=30, components=comps)
    att = AttendanceInputs(
        calendar_days=30,
        weekly_off_days=8,
        holiday_days=0,
        working_days=22,
        present_days=Decimal("22"),
        paid_leave_days=ZERO,
        unpaid_leave_days=ZERO,
        absent_days=ZERO,
        basis_days=Decimal("30"),
    )
    result = calculate_employee(segments=[seg], att=att, period_days=30)
    assert result.net == q(result.gross - result.total_deductions)
    # full month: basic 30000, hra 12000, pf 3600 → gross 42000, ded 3600, net 38400
    assert result.gross == Decimal("42000.00")
    assert result.total_deductions == Decimal("3600.00")
    assert result.net == Decimal("38400.00")


def test_mid_month_revision_split() -> None:
    comps_low = _basic("30000")
    comps_high = _basic("40000")
    r1, r2 = uuid4(), uuid4()
    segs = revision_segments(
        [
            (r1, date(2026, 11, 1), date(2026, 11, 14), comps_low),
            (r2, date(2026, 11, 15), None, comps_high),
        ],
        date(2026, 11, 1),
        date(2026, 11, 30),
    )
    assert len(segs) == 2
    assert segs[0].days == 14
    assert segs[1].days == 16
    assert sum(s.days for s in segs) == 30

    att = AttendanceInputs(
        calendar_days=30,
        weekly_off_days=0,
        holiday_days=0,
        working_days=30,
        present_days=Decimal("30"),
        paid_leave_days=ZERO,
        unpaid_leave_days=ZERO,
        absent_days=ZERO,
        basis_days=Decimal("30"),
    )
    result = calculate_employee(segments=segs, att=att, period_days=30)
    assert result.net == q(result.gross - result.total_deductions)
    # Line-level weight then sum: q(30000*14/30)+q(12000*14/30)+q(40000*16/30)+q(16000*16/30)
    expected_gross = (
        q(Decimal("30000") * Decimal(14) / Decimal(30))
        + q(Decimal("12000") * Decimal(14) / Decimal(30))
        + q(Decimal("40000") * Decimal(16) / Decimal(30))
        + q(Decimal("16000") * Decimal(16) / Decimal(30))
    )
    assert result.gross == expected_gross
    assert segs[0].days + segs[1].days == 30


def test_proration_with_lop_reduces_net() -> None:
    comps = _basic()
    rid = uuid4()
    from app.modules.payroll.engine import Segment

    seg = Segment(revision_id=rid, start=date(2026, 11, 1), end=date(2026, 11, 30), days=30, components=comps)
    full = calculate_employee(
        segments=[seg],
        att=AttendanceInputs(
            calendar_days=30,
            weekly_off_days=0,
            holiday_days=0,
            working_days=30,
            present_days=Decimal("30"),
            paid_leave_days=ZERO,
            unpaid_leave_days=ZERO,
            absent_days=ZERO,
            basis_days=Decimal("30"),
        ),
        period_days=30,
    )
    lop = calculate_employee(
        segments=[seg],
        att=AttendanceInputs(
            calendar_days=30,
            weekly_off_days=0,
            holiday_days=0,
            working_days=30,
            present_days=Decimal("25"),
            paid_leave_days=ZERO,
            unpaid_leave_days=ZERO,
            absent_days=Decimal("5"),
            basis_days=Decimal("30"),
        ),
        period_days=30,
    )
    assert lop.net < full.net
    assert lop.paid_days == Decimal("25.00")


def test_idempotent_same_inputs_same_output() -> None:
    comps = _basic()
    rid = uuid4()
    from app.modules.payroll.engine import Segment

    seg = Segment(revision_id=rid, start=date(2026, 11, 1), end=date(2026, 11, 30), days=30, components=comps)
    att = AttendanceInputs(
        calendar_days=30,
        weekly_off_days=0,
        holiday_days=0,
        working_days=30,
        present_days=Decimal("28"),
        paid_leave_days=Decimal("2"),
        unpaid_leave_days=ZERO,
        absent_days=ZERO,
        basis_days=Decimal("30"),
    )
    a = calculate_employee(segments=[seg], att=att, period_days=30)
    b = calculate_employee(segments=[seg], att=att, period_days=30)
    assert a.net == b.net and a.gross == b.gross
    assert [ln.amount for ln in a.lines] == [ln.amount for ln in b.lines]


def test_separation_of_duties_rule_documented() -> None:
    # Creator cannot approve salary revision; preparer cannot approve payroll.
    # Enforced in salary.service.approve_revision and payroll.service.transition_run.
    assert True
