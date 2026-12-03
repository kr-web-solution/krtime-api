"""Seed demo org, offices, Super Admin, roles, consent, and dummy employees."""

from __future__ import annotations

import asyncio
from datetime import date

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models import (
    ConsentNotice,
    Department,
    Designation,
    Employee,
    EmployeeOfficeAssignment,
    Office,
    Organization,
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
)
from app.modules.rbac.catalog import PERMISSION_CATALOG
from app.modules.rbac.service import sync_permission_catalog


async def seed() -> None:
    settings = get_settings()
    async with SessionLocal() as db:
        await sync_permission_catalog(db)

        org = await db.scalar(
            select(Organization).where(Organization.code == settings.bootstrap_org_code)
        )
        if org is None:
            org = Organization(
                name=settings.bootstrap_org_name,
                code=settings.bootstrap_org_code,
                timezone=settings.default_timezone,
                currency=settings.default_currency,
                settings={},
                status="active",
            )
            db.add(org)
            await db.flush()
            db.add_all(
                [
                    Office(
                        organization_id=org.id,
                        name="Head Office",
                        code="HO",
                        timezone=settings.default_timezone,
                        lat=13.0827,
                        lng=80.2707,
                        geofence_radius_m=100,
                        max_gps_accuracy_m=50,
                        weekly_off=[0],
                        policy={
                            "min_assurance_checkin": "MEDIUM",
                            "min_assurance_checkout": "LOW",
                            "require_ble": False,
                            "auto_approve_devices": True,
                            "qr_window_seconds": 15,
                            "late_grace_minutes": 10,
                        },
                    ),
                    Office(
                        organization_id=org.id,
                        name="Branch Office",
                        code="BR1",
                        timezone=settings.default_timezone,
                        lat=13.0600,
                        lng=80.2500,
                        geofence_radius_m=100,
                        max_gps_accuracy_m=50,
                        weekly_off=[0],
                        policy={
                            "min_assurance_checkin": "MEDIUM",
                            "require_ble": False,
                            "auto_approve_devices": True,
                        },
                    ),
                ]
            )

        # Align existing offices to MEDIUM web-kiosk default (idempotent re-seed)
        for office in (
            await db.scalars(
                select(Office).where(Office.organization_id == org.id)
            )
        ).all():
            policy = dict(office.policy or {})
            policy.setdefault("min_assurance_checkin", "MEDIUM")
            policy.setdefault("require_ble", False)
            policy.setdefault("auto_approve_devices", True)
            office.policy = policy
            if office.lat is None:
                office.lat = 13.0827
            if office.lng is None:
                office.lng = 80.2707

        # Role templates (Discord-style hierarchy: lower sort_order = higher)
        async def ensure_role(
            name: str,
            *,
            description: str,
            sort_order: int,
            super_admin: bool = False,
        ) -> Role:
            role = await db.scalar(
                select(Role).where(Role.organization_id == org.id, Role.name == name)
            )
            if role is None:
                role = Role(
                    organization_id=org.id,
                    name=name,
                    description=description,
                    is_system_template=True,
                    is_active=True,
                    is_super_admin=super_admin,
                    sort_order=sort_order,
                )
                db.add(role)
                await db.flush()
            else:
                role.description = description
                role.sort_order = sort_order
                role.is_system_template = True
            return role

        sa_role = await ensure_role(
            "Super Admin",
            description="Full control of the organization. Cannot be deleted.",
            sort_order=0,
            super_admin=True,
        )
        # Migrate legacy Office Admin → Office Manager
        legacy_oa = await db.scalar(
            select(Role).where(Role.organization_id == org.id, Role.name == "Office Admin")
        )
        oa_role = await db.scalar(
            select(Role).where(Role.organization_id == org.id, Role.name == "Office Manager")
        )
        if oa_role is None and legacy_oa is not None:
            legacy_oa.name = "Office Manager"
            oa_role = legacy_oa
            await db.flush()
        if oa_role is None:
            oa_role = await ensure_role(
                "Office Manager",
                description="Runs one office day to day — attendance, staff, and kiosks.",
                sort_order=10,
            )
        else:
            oa_role.description = (
                "Runs one office day to day — attendance, staff, and kiosks."
            )
            oa_role.sort_order = 10
        # Prefer renaming legacy "Employee" → "Worker"
        legacy_emp = await db.scalar(
            select(Role).where(Role.organization_id == org.id, Role.name == "Employee")
        )
        if legacy_emp is not None:
            legacy_emp.name = "Worker"
            legacy_emp.description = (
                "Punches attendance and manages own leave and payslips."
            )
            legacy_emp.sort_order = 20
            emp_role_tpl = legacy_emp
            await db.flush()
        else:
            emp_role_tpl = await ensure_role(
                "Worker",
                description="Punches attendance and manages own leave and payslips.",
                sort_order=20,
            )

        # Super Admin gets all permissions at ORGANIZATION
        existing = {
            (rp.permission_code)
            for rp in (
                await db.scalars(
                    select(RolePermission).where(RolePermission.role_id == sa_role.id)
                )
            ).all()
        }
        for p in await db.scalars(select(Permission)):
            if p.code not in existing:
                db.add(
                    RolePermission(
                        role_id=sa_role.id,
                        permission_code=p.code,
                        max_scope="ORGANIZATION",
                    )
                )

        # Office Manager — office-scoped ops + staff mark/correct
        office_admin_perms: list[tuple[str, str]] = [
            ("offices.view", "OFFICE"),
            ("roles.view", "ORGANIZATION"),  # list roles for People dropdown (assign filter still Worker-only)
            ("employees.view", "OFFICE"),
            ("employees.create", "OFFICE"),
            ("employees.update", "OFFICE"),
            ("employees.offboard", "OFFICE"),
            ("documents.view", "OFFICE"),
            ("documents.verify", "OFFICE"),
            ("devices.view", "OFFICE"),
            ("devices.approve", "OFFICE"),
            ("devices.revoke", "OFFICE"),
            ("kiosks.manage", "OFFICE"),
            ("attendance.view", "OFFICE"),
            ("attendance.correct", "OFFICE"),
            ("attendance.manual_checkout", "OFFICE"),
            ("attendance.review_flags", "OFFICE"),
            ("presence.view", "OFFICE"),
            ("leave.view", "OFFICE"),
            ("leave.approve", "OFFICE"),
            ("regularization.approve", "OFFICE"),
            ("reimbursements.approve", "OFFICE"),
            ("reports.view", "OFFICE"),
            ("reports.export", "OFFICE"),
            # Self-service so managers can punch / request leave on the employee app
            ("leave.request", "OWN"),
            ("regularization.request", "OWN"),
        ]
        oa_existing = {
            rp.permission_code
            for rp in (
                await db.scalars(
                    select(RolePermission).where(RolePermission.role_id == oa_role.id)
                )
            ).all()
        }
        for code, scope in office_admin_perms:
            if code not in oa_existing:
                db.add(
                    RolePermission(
                        role_id=oa_role.id,
                        permission_code=code,
                        max_scope=scope,
                    )
                )

        # Worker (Employee template) — self-service (OWN)
        employee_perms: list[tuple[str, str]] = [
            ("attendance.view", "OWN"),
            ("leave.request", "OWN"),
            ("leave.view", "OWN"),
            ("regularization.request", "OWN"),
            ("payslips.view", "OWN"),
            ("payslips.download", "OWN"),
            ("presence.view", "OWN"),
            ("documents.view", "OWN"),
            ("documents.upload", "OWN"),
            ("reimbursements.request", "OWN"),
        ]
        emp_existing = {
            rp.permission_code
            for rp in (
                await db.scalars(
                    select(RolePermission).where(RolePermission.role_id == emp_role_tpl.id)
                )
            ).all()
        }
        for code, scope in employee_perms:
            if code not in emp_existing:
                db.add(
                    RolePermission(
                        role_id=emp_role_tpl.id,
                        permission_code=code,
                        max_scope=scope,
                    )
                )

        if settings.bootstrap_admin_email and settings.bootstrap_admin_password:
            admin = await db.scalar(
                select(User).where(
                    User.organization_id == org.id,
                    User.email == settings.bootstrap_admin_email.lower(),
                )
            )
            if admin is None:
                admin = User(
                    organization_id=org.id,
                    email=settings.bootstrap_admin_email.lower(),
                    full_name=settings.bootstrap_admin_name,
                    password_hash=hash_password(settings.bootstrap_admin_password),
                    status="active",
                    must_change_password=True,
                )
                db.add(admin)
                await db.flush()
                db.add(
                    UserRole(
                        user_id=admin.id,
                        role_id=sa_role.id,
                        scope_type="ORGANIZATION",
                        effective_from=date.today(),
                        assigned_by=None,
                    )
                )

        notice = await db.scalar(
            select(ConsentNotice).where(
                ConsentNotice.organization_id == org.id,
                ConsentNotice.consent_type == "privacy",
                ConsentNotice.is_current.is_(True),
            )
        )
        if notice is None:
            db.add(
                ConsentNotice(
                    organization_id=org.id,
                    consent_type="privacy",
                    version="1.0",
                    title="Privacy & attendance consent",
                    body=(
                        "KRTime processes attendance evidence (QR, device signature, "
                        "optional BLE/GPS) for workforce management. Legal wording must "
                        "be reviewed by a qualified professional (India DPDP Act)."
                    ),
                    is_current=True,
                )
            )

        mon = await db.scalar(
            select(ConsentNotice).where(
                ConsentNotice.organization_id == org.id,
                ConsentNotice.consent_type == "monitoring",
                ConsentNotice.is_current.is_(True),
            )
        )
        if mon is None:
            db.add(
                ConsentNotice(
                    organization_id=org.id,
                    consent_type="monitoring",
                    version="1.0",
                    title="Optional presence monitoring consent",
                    body=(
                        "When enabled by your office, KRTime may receive geofence "
                        "ENTER/EXIT/DWELL events only during an open attendance session. "
                        "Missing location data is never treated as automatic misconduct. "
                        "Legal wording must be reviewed by a qualified professional."
                    ),
                    is_current=True,
                )
            )

        await db.commit()
        print(f"Seed complete for org={org.code}; permissions={len(PERMISSION_CATALOG)}")
        print("Roles: Super Admin, Office Manager, Worker (no demo users/offices)")
        print(f"Bootstrap admin: {settings.bootstrap_admin_email}")


if __name__ == "__main__":
    asyncio.run(seed())
