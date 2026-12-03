"""Add Discord-style role sort_order.

Revision ID: 20261129_0010
Revises: 20261129_0009
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261129_0010"
down_revision: str | None = "20261129_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "roles",
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="100"),
    )
    op.create_index("ix_roles_sort_order", "roles", ["organization_id", "sort_order"])


def downgrade() -> None:
    op.drop_index("ix_roles_sort_order", table_name="roles")
    op.drop_column("roles", "sort_order")
