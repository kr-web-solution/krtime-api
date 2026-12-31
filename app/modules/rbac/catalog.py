"""Code-defined permission catalog — synced to DB on startup."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PermissionDef:
    code: str
    module: str
    description: str
    allowed_scopes: tuple[str, ...]


SCOPE_ORG = ("ORGANIZATION",)
SCOPE_OFFICE = ("ORGANIZATION", "OFFICE")
SCOPE_TEAM = ("ORGANIZATION", "OFFICE", "TEAM")
SCOPE_OWN = ("ORGANIZATION", "OFFICE", "TEAM", "OWN")

PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef("org.view", "organization", "View organization", SCOPE_ORG),
    PermissionDef("org.update", "organization", "Update organization", SCOPE_ORG),
    PermissionDef("offices.view", "organization", "View offices", SCOPE_OFFICE),
    PermissionDef("offices.manage", "organization", "Manage offices", SCOPE_ORG),
    PermissionDef("employees.view", "employees", "View employees", SCOPE_OWN),
    PermissionDef("employees.create", "employees", "Create employees", SCOPE_OFFICE),
    PermissionDef("employees.update", "employees", "Update employees", SCOPE_OFFICE),
    PermissionDef("employees.offboard", "employees", "Offboard employees", SCOPE_OFFICE),
    PermissionDef("employees.view_sensitive", "employees", "View bank/statutory", SCOPE_OFFICE),
    PermissionDef("employees.export", "employees", "Export employees", SCOPE_OFFICE),
    PermissionDef("documents.view", "documents", "View documents", SCOPE_OWN),
    PermissionDef("documents.upload", "documents", "Upload documents", SCOPE_OWN),
    PermissionDef("documents.verify", "documents", "Verify documents", SCOPE_OFFICE),
    PermissionDef("devices.view", "devices", "View devices", SCOPE_OFFICE),
    PermissionDef("devices.approve", "devices", "Approve devices", SCOPE_OFFICE),
    PermissionDef("devices.revoke", "devices", "Revoke devices", SCOPE_OFFICE),
    PermissionDef("kiosks.manage", "devices", "Manage kiosks", SCOPE_OFFICE),
    PermissionDef("attendance.view", "attendance", "View attendance", SCOPE_OWN),
    PermissionDef("attendance.correct", "attendance", "Correct attendance", SCOPE_OFFICE),
    PermissionDef("attendance.manual_checkout", "attendance", "Manual checkout", SCOPE_OFFICE),
    PermissionDef("attendance.review_flags", "attendance", "Review flags", SCOPE_OFFICE),
    PermissionDef("presence.view", "attendance", "View presence", SCOPE_OFFICE),
    PermissionDef("regularization.request", "regularization", "Request regularization", SCOPE_OWN),
    PermissionDef("regularization.approve", "regularization", "Approve regularization", SCOPE_TEAM),
    PermissionDef("shifts.manage", "shifts", "Manage shifts", SCOPE_ORG),
    PermissionDef("holidays.manage", "shifts", "Manage holidays", SCOPE_ORG),
    PermissionDef("leave.request", "leave", "Request leave", SCOPE_OWN),
    PermissionDef("leave.view", "leave", "View leave", SCOPE_OWN),
    PermissionDef("leave.approve", "leave", "Approve leave", SCOPE_TEAM),
    PermissionDef("leave.manage_policies", "leave", "Manage leave policies", SCOPE_ORG),
    PermissionDef("leave.adjust_balance", "leave", "Adjust leave balance", SCOPE_ORG),
    PermissionDef("salary.view", "salary", "View salary", SCOPE_OWN),
    PermissionDef("salary.create", "salary", "Create salary revision", SCOPE_ORG),
    PermissionDef("salary.approve", "salary", "Approve salary revision", SCOPE_ORG),
    PermissionDef("salary_components.manage", "salary", "Manage salary components", SCOPE_ORG),
    PermissionDef("statutory.manage", "salary", "Manage statutory rules", SCOPE_ORG),
    PermissionDef("payroll.prepare", "payroll", "Prepare payroll", SCOPE_ORG),
    PermissionDef("payroll.calculate", "payroll", "Calculate payroll", SCOPE_ORG),
    PermissionDef("payroll.review", "payroll", "Review payroll", SCOPE_ORG),
    PermissionDef("payroll.approve", "payroll", "Approve payroll", SCOPE_ORG),
    PermissionDef("payroll.finalize", "payroll", "Finalize payroll", SCOPE_ORG),
    PermissionDef("payroll.mark_paid", "payroll", "Mark payroll paid", SCOPE_ORG),
    PermissionDef("payroll.reopen", "payroll", "Reopen payroll", SCOPE_ORG),
    PermissionDef("payroll.adjust", "payroll", "Adjust payroll", SCOPE_ORG),
    PermissionDef("payslips.generate", "payslips", "Generate payslips", SCOPE_ORG),
    PermissionDef("payslips.view", "payslips", "View payslips", SCOPE_OWN),
    PermissionDef("payslips.download", "payslips", "Download payslips", SCOPE_OWN),
    PermissionDef("payslips.reissue", "payslips", "Reissue payslips", SCOPE_ORG),
    PermissionDef("loans.manage", "finance", "Manage loans", SCOPE_ORG),
    PermissionDef("reimbursements.request", "finance", "Request reimbursement", SCOPE_OWN),
    PermissionDef("reimbursements.approve", "finance", "Approve reimbursement", SCOPE_OFFICE),
    PermissionDef("users.manage", "access", "Manage users", SCOPE_ORG),
    PermissionDef("roles.view", "access", "View roles", SCOPE_ORG),
    PermissionDef("roles.create", "access", "Create roles", SCOPE_ORG),
    PermissionDef("roles.update", "access", "Update roles", SCOPE_ORG),
    PermissionDef("roles.delete", "access", "Delete roles", SCOPE_ORG),
    PermissionDef("permissions.assign", "access", "Assign permissions to roles", SCOPE_ORG),
    PermissionDef("role_assignments.manage", "access", "Manage role assignments", SCOPE_ORG),
    PermissionDef("reports.view", "reports", "View reports", SCOPE_OFFICE),
    PermissionDef("reports.export", "reports", "Export reports", SCOPE_OFFICE),
    PermissionDef("audit.view", "reports", "View audit log", SCOPE_ORG),
    PermissionDef("consent.view", "reports", "View consent records", SCOPE_ORG),
    PermissionDef("settings.manage", "settings", "Manage settings", SCOPE_ORG),
    PermissionDef("retention.manage", "settings", "Manage retention", SCOPE_ORG),
    PermissionDef("roster.manage", "shifts", "Manage roster and open shifts", SCOPE_OFFICE),
    PermissionDef("tasks.manage", "tasks", "Manage task templates and board", SCOPE_OFFICE),
    PermissionDef("tasks.own", "tasks", "View and complete own tasks", SCOPE_OWN),
    PermissionDef("tips.manage", "finance", "Manage tip pools", SCOPE_OFFICE),
    PermissionDef("billing.view", "billing", "View subscription", SCOPE_ORG),
    PermissionDef("billing.manage", "billing", "Manage subscription", SCOPE_ORG),
)

SCOPE_WIDTH = {"OWN": 1, "TEAM": 2, "OFFICE": 3, "ORGANIZATION": 4}


def wider_scope(a: str, b: str) -> str:
    return a if SCOPE_WIDTH.get(a, 0) >= SCOPE_WIDTH.get(b, 0) else b


def scope_at_most(held: str, requested: str) -> bool:
    return SCOPE_WIDTH.get(held, 0) >= SCOPE_WIDTH.get(requested, 0)
