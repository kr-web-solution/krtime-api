"""Remove all users and operational data; keep only Super Admin (+ org + permissions).

Usage:
  python -m app.scripts.wipe_except_super_admin
"""

from __future__ import annotations

import asyncio
from datetime import date

from sqlalchemy import delete, select, text

from app.core.database import SessionLocal
from app.models import Role, User, UserRole


# Do NOT include `offices` here: TRUNCATE ... CASCADE would wipe `user_roles`
# (FK scope_office_id → offices). Offices are DELETE'd after truncate.
_TRUNCATE_TABLES = (
    "attendance_flags",
    "attendance_attempts",
    "attendance_sessions",
    "attendance_challenges",
    "idempotency_keys",
    "presence_events",
    "presence_alerts",
    "presence_sessions",
    "kiosk_provisioning_codes",
    "office_kiosks",
    "device_enrollment_codes",
    "employee_devices",
    "device_change_requests",
    "user_workstations",
    "consent_records",
    "push_tokens",
    "notifications",
    "leave_ledger",
    "leave_requests",
    "leave_policies",
    "leave_types",
    "regularization_requests",
    "overtime_requests",
    "holidays",
    "holiday_calendars",
    "shifts",
    "payslip_versions",
    "payslips",
    "payslip_bulk_jobs",
    "payroll_lines",
    "payroll_adjustments",
    "payroll_run_employees",
    "payroll_runs",
    "payroll_periods",
    "loan_repayments",
    "employee_loans",
    "reimbursements",
    "employee_salary_items",
    "employee_salary_revisions",
    "salary_template_items",
    "salary_templates",
    "salary_components",
    "statutory_rules",
    "employee_office_assignments",
    "employee_history",
    "employees",
    "departments",
    "designations",
    "login_attempts",
    "audit_logs",
)


async def main() -> None:
    async with SessionLocal() as db:
        sa_roles = list(
            (await db.scalars(select(Role).where(Role.is_super_admin.is_(True)))).all()
        )
        if not sa_roles:
            raise SystemExit("No Super Admin role found — abort")
        sa_role_ids = {r.id for r in sa_roles}
        org_ids = {r.organization_id for r in sa_roles}

        sa_user_ids = set(
            (
                await db.scalars(
                    select(UserRole.user_id).where(UserRole.role_id.in_(sa_role_ids))
                )
            ).all()
        )
        if not sa_user_ids:
            # Fallback: bootstrap admin email still present without role row
            from app.core.config import get_settings

            email = (get_settings().bootstrap_admin_email or "").lower()
            if email:
                uid = await db.scalar(
                    select(User.id).where(
                        User.email == email,
                        User.organization_id.in_(org_ids),
                    )
                )
                if uid:
                    sa_user_ids = {uid}
        if not sa_user_ids:
            raise SystemExit("No Super Admin user found — abort")

        sa_emails = list(
            (
                await db.scalars(select(User.email).where(User.id.in_(sa_user_ids)))
            ).all()
        )
        print(f"Keeping Super Admin: {', '.join(sa_emails)}")
        print(f"Orgs: {len(org_ids)} · SA roles: {len(sa_role_ids)}")

        await db.execute(text("DELETE FROM refresh_tokens"))

        joined = ", ".join(_TRUNCATE_TABLES)
        await db.execute(text(f"TRUNCATE TABLE {joined} RESTART IDENTITY CASCADE"))

        # Clear office scopes on role rows, then delete offices (avoids CASCADE→user_roles)
        await db.execute(
            text("UPDATE user_roles SET scope_office_id = NULL WHERE scope_office_id IS NOT NULL")
        )
        await db.execute(text("DELETE FROM offices"))

        await db.execute(delete(UserRole).where(~UserRole.user_id.in_(sa_user_ids)))
        role_list = ", ".join(f"'{i}'" for i in sa_role_ids)
        org_list = ", ".join(f"'{i}'" for i in org_ids)
        user_list = ", ".join(f"'{i}'" for i in sa_user_ids)
        await db.execute(
            text(f"DELETE FROM role_permissions WHERE role_id NOT IN ({role_list})")
        )
        await db.execute(
            text(
                f"DELETE FROM roles WHERE organization_id IN ({org_list}) "
                f"AND id NOT IN ({role_list})"
            )
        )
        await db.execute(
            text(
                f"DELETE FROM users WHERE organization_id IN ({org_list}) "
                f"AND id NOT IN ({user_list})"
            )
        )

        for role in sa_roles:
            role.name = "Super Admin"
            role.description = "Full control of the organization. Cannot be deleted."
            role.sort_order = 0
            role.is_active = True
            role.is_super_admin = True

        sa_role_id = next(iter(sa_role_ids))
        for user in (
            await db.scalars(select(User).where(User.id.in_(sa_user_ids)))
        ).all():
            user.deleted_at = None
            user.status = "active"
            user.token_version = int(user.token_version or 0) + 1
            user.must_change_password = False
            user.permission_version = int(user.permission_version or 0) + 1
            existing = await db.scalar(
                select(UserRole.id).where(
                    UserRole.user_id == user.id,
                    UserRole.role_id == sa_role_id,
                    UserRole.effective_to.is_(None),
                )
            )
            if existing is None:
                db.add(
                    UserRole(
                        user_id=user.id,
                        role_id=sa_role_id,
                        scope_type="ORGANIZATION",
                        scope_office_id=None,
                        effective_from=date.today(),
                        assigned_by=None,
                    )
                )

        await db.commit()
        print("Wipe complete — only Super Admin remains.")
        print("Re-run `python -m app.scripts.seed` if you need Worker/Office Manager templates.")


if __name__ == "__main__":
    asyncio.run(main())
