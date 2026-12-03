"""Add production face embedding columns on employees.

Revision ID: 20261130_0011
Revises: 20261129_0010
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261130_0011"
down_revision: str | None = "20261129_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("employees", sa.Column("face_embedding_enc", sa.Text(), nullable=True))
    op.add_column("employees", sa.Column("face_model_version", sa.String(length=64), nullable=True))
    op.add_column(
        "employees",
        sa.Column("face_enrolled_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("employees", "face_enrolled_at")
    op.drop_column("employees", "face_model_version")
    op.drop_column("employees", "face_embedding_enc")
