"""Phase 3 presence monitoring.

Revision ID: 20261128_0004
Revises: 20261128_0003
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261128_0004"
down_revision: str | None = "20261128_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "presence_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "attendance_session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("attendance_sessions.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "office_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("offices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("state_since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("monitoring_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index(
        "ix_presence_sessions_attendance_session_id",
        "presence_sessions",
        ["attendance_session_id"],
    )
    op.create_index("ix_presence_sessions_organization_id", "presence_sessions", ["organization_id"])
    op.create_index("ix_presence_sessions_employee_id", "presence_sessions", ["employee_id"])
    op.create_index("ix_presence_sessions_office_id", "presence_sessions", ["office_id"])

    op.create_table(
        "presence_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "presence_session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("presence_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("client_event_id", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("lat", sa.Float(), nullable=True),
        sa.Column("lng", sa.Float(), nullable=True),
        sa.Column("accuracy_m", sa.Float(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("meta", postgresql.JSONB(), nullable=True),
        sa.UniqueConstraint("client_event_id", name="uq_presence_event_client_id"),
    )
    op.create_index(
        "ix_presence_events_presence_session_id", "presence_events", ["presence_session_id"]
    )
    op.create_index("ix_presence_events_received_at", "presence_events", ["received_at"])

    op.create_table(
        "presence_alerts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "presence_session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("presence_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "office_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("offices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("alert_code", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("disclaimer", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("reviewed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index(
        "ix_presence_alerts_presence_session_id", "presence_alerts", ["presence_session_id"]
    )
    op.create_index("ix_presence_alerts_organization_id", "presence_alerts", ["organization_id"])
    op.create_index("ix_presence_alerts_office_id", "presence_alerts", ["office_id"])
    op.create_index("ix_presence_alerts_employee_id", "presence_alerts", ["employee_id"])

    for table in ("presence_sessions", "presence_alerts"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_org_isolation ON {table}
            USING (
              coalesce(current_setting('app.org_id', true), '') = ''
              OR organization_id::text = current_setting('app.org_id', true)
            )
            WITH CHECK (
              coalesce(current_setting('app.org_id', true), '') = ''
              OR organization_id::text = current_setting('app.org_id', true)
            )
            """
        )


def downgrade() -> None:
    for table in ("presence_alerts", "presence_events", "presence_sessions"):
        op.drop_table(table)
