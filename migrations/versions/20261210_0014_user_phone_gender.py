"""Users: phone as primary identity + gender.

Revision ID: 20261210_0014
Revises: 20261210_0013
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261210_0014"
down_revision: str | None = "20261210_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("gender", sa.String(32), nullable=True))
    op.create_index("ix_users_phone", "users", ["phone"], unique=False)
    # Unique among non-null phones (soft-deleted rows may reuse later via app logic).
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_users_phone_active
        ON users (phone)
        WHERE phone IS NOT NULL AND deleted_at IS NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_users_phone_active")
    op.drop_index("ix_users_phone", table_name="users")
    op.drop_column("users", "gender")
