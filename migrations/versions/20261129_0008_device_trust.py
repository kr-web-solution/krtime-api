"""One-account one-device trust tables.

Revision ID: 20261129_0008
Revises: 20261128_0007
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261129_0008"
down_revision: str | None = "20261128_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_workstations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("secret_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("label", sa.String(160), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("last_ip", sa.String(64), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="TRUSTED"),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_user_workstations_user_id", "user_workstations", ["user_id"])
    op.create_index(
        "ix_user_workstations_organization_id", "user_workstations", ["organization_id"]
    )

    op.create_table(
        "device_change_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="PENDING"),
        sa.Column("old_device_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("old_label", sa.String(160), nullable=True),
        sa.Column("new_secret_hash", sa.String(128), nullable=True),
        sa.Column("new_public_key", sa.String(512), nullable=True),
        sa.Column(
            "new_employee_device_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employee_devices.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("new_label", sa.String(160), nullable=True),
        sa.Column("new_user_agent", sa.String(512), nullable=True),
        sa.Column("new_ip", sa.String(64), nullable=True),
        sa.Column("reviewed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_device_change_requests_user_id", "device_change_requests", ["user_id"])
    op.create_index(
        "ix_device_change_requests_organization_id",
        "device_change_requests",
        ["organization_id"],
    )


def downgrade() -> None:
    op.drop_table("device_change_requests")
    op.drop_table("user_workstations")
