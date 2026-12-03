"""Permission catalog + anti-escalation unit tests."""

from __future__ import annotations

from app.modules.rbac.catalog import PERMISSION_CATALOG, scope_at_most, wider_scope
from app.modules.rbac.service import can_grant_permission


def test_catalog_codes_unique() -> None:
    codes = [p.code for p in PERMISSION_CATALOG]
    assert len(codes) == len(set(codes))
    assert "org.view" in codes
    assert "payroll.approve" in codes


def test_scope_ordering() -> None:
    assert wider_scope("OWN", "OFFICE") == "OFFICE"
    assert wider_scope("ORGANIZATION", "TEAM") == "ORGANIZATION"
    assert scope_at_most("ORGANIZATION", "OFFICE")
    assert not scope_at_most("OWN", "OFFICE")


def test_anti_escalation_cannot_grant_wider() -> None:
    grants = {"employees.view": "OWN", "roles.view": "ORGANIZATION"}
    assert not can_grant_permission(grants, "employees.view", "OFFICE", is_super_admin=False)
    assert can_grant_permission(grants, "employees.view", "OWN", is_super_admin=False)
    assert can_grant_permission(
        grants, "employees.create", "ORGANIZATION", is_super_admin=True
    )
    assert not can_grant_permission(
        grants, "employees.create", "ORGANIZATION", is_super_admin=False
    )
