"""Employee default shift + seed General shifts with 10m grace.

Revision ID: 20261130_0012
Revises: 20261130_0011
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261130_0012"
down_revision: str | None = "20261130_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "employees",
        sa.Column("default_shift_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_employees_default_shift_id",
        "employees",
        "shifts",
        ["default_shift_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_employees_default_shift_id",
        "employees",
        ["default_shift_id"],
    )

    # Ensure assignment.shift_id FK exists (idempotent for older DBs)
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    fks = {fk["name"] for fk in inspector.get_foreign_keys("employee_office_assignments")}
    if "fk_employee_office_assignments_shift_id" not in fks:
        op.create_foreign_key(
            "fk_employee_office_assignments_shift_id",
            "employee_office_assignments",
            "shifts",
            ["shift_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Normalize grace to 10 minutes
    op.execute(sa.text("UPDATE shifts SET grace_minutes = 10 WHERE grace_minutes IS NULL OR grace_minutes < 0"))

    # Seed a General shift per org that has none
    op.execute(
        sa.text(
            """
            INSERT INTO shifts (
                id, organization_id, name, start_time, end_time,
                break_minutes, grace_minutes, is_overnight, weekly_off, is_active,
                created_at, updated_at
            )
            SELECT
                gen_random_uuid(),
                o.id,
                'General',
                TIME '09:00',
                TIME '18:00',
                60,
                10,
                false,
                '[5, 6]'::jsonb,
                true,
                NOW(),
                NOW()
            FROM organizations o
            WHERE NOT EXISTS (
                SELECT 1 FROM shifts s WHERE s.organization_id = o.id
            )
            """
        )
    )

    # Backfill employee.default_shift_id from PRIMARY assignment
    op.execute(
        sa.text(
            """
            UPDATE employees e
            SET default_shift_id = a.shift_id
            FROM employee_office_assignments a
            WHERE a.employee_id = e.id
              AND a.kind = 'PRIMARY'
              AND a.effective_to IS NULL
              AND a.shift_id IS NOT NULL
              AND e.default_shift_id IS NULL
              AND e.deleted_at IS NULL
            """
        )
    )

    # Remaining active employees → org General (or any active) shift
    op.execute(
        sa.text(
            """
            UPDATE employees e
            SET default_shift_id = (
                SELECT s.id
                FROM shifts s
                WHERE s.organization_id = e.organization_id
                  AND s.is_active = true
                ORDER BY CASE WHEN s.name = 'General' THEN 0 ELSE 1 END, s.created_at
                LIMIT 1
            )
            WHERE e.default_shift_id IS NULL
              AND e.deleted_at IS NULL
            """
        )
    )

    # Sync PRIMARY assignment.shift_id from employee default
    op.execute(
        sa.text(
            """
            UPDATE employee_office_assignments a
            SET shift_id = e.default_shift_id
            FROM employees e
            WHERE a.employee_id = e.id
              AND a.kind = 'PRIMARY'
              AND a.effective_to IS NULL
              AND e.default_shift_id IS NOT NULL
              AND a.shift_id IS NULL
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_employees_default_shift_id", table_name="employees")
    op.drop_constraint("fk_employees_default_shift_id", "employees", type_="foreignkey")
    op.drop_column("employees", "default_shift_id")
