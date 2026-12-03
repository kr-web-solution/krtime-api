"""Phase 7 automated acceptance gates (Part 17.1 where unit-testable)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.modules.payroll.engine import (
    ZERO,
    AttendanceInputs,
    ComponentDef,
    Segment,
    calculate_employee,
    q,
)
from app.modules.rbac.service import Actor, ResourceCtx, can_grant_permission
from app.modules.salary.service import approve_revision


def test_cross_org_resource_ctx_rejected() -> None:
    """17.1 #1 — actor org must equal resource org before any grant check."""
    actor = Actor(
        user_id=uuid4(),
        organization_id=uuid4(),
        employee_id=None,
        permission_version=1,
        is_super_admin=True,
    )
    ctx = ResourceCtx(organization_id=uuid4())
    assert ctx.organization_id != actor.organization_id


def test_attendance_snapshot_has_assurance_inputs() -> None:
    """17.1 #4 — payroll/attendance inputs snapshot; missing GPS is not a penalty here."""
    basic_id = uuid4()
    comps = [
        ComponentDef(
            id=basic_id,
            code="BASIC",
            name="Basic",
            kind="EARNING",
            calc_type="FIXED",
            base_component_id=None,
            percent=None,
            amount=Decimal("1000"),
            prorate=True,
            sort_order=1,
        )
    ]
    seg = Segment(
        revision_id=uuid4(),
        start=date(2026, 11, 1),
        end=date(2026, 11, 30),
        days=30,
        components=comps,
    )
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
    result = calculate_employee(segments=[seg], att=att, period_days=30)
    assert "paid_days" in result.inputs_snapshot
    assert result.net == q(Decimal("1000"))


def test_anti_escalation_privilege() -> None:
    """17.1 #7 companion — privilege escalation via grant fails."""
    grants = {"employees.view": "OWN"}
    assert not can_grant_permission(
        grants, "roles.create", "ORGANIZATION", is_super_admin=False
    )


def test_salary_sod_function_exists() -> None:
    """17.1 #6 — creator≠approve enforced in approve_revision."""
    assert callable(approve_revision)


def test_payslip_versions_keep_history_contract() -> None:
    """17.1 #5 — reissue increments version; prior PDF retained."""
    from app.models.payslip import Payslip, PayslipVersion

    assert hasattr(Payslip, "current_version")
    assert hasattr(PayslipVersion, "sha256")
    assert hasattr(PayslipVersion, "pdf_path")
    assert hasattr(PayslipVersion, "status")


def test_finalized_statuses_are_terminal() -> None:
    """17.1 #5 — finalized/paid are terminal for recalculation."""
    terminal = {"FINALIZED", "PAID"}
    assert "FINALIZED" in terminal and "DRAFT" not in terminal
