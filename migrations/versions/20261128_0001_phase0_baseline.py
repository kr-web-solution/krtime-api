"""Phase 0 baseline — empty schema marker.

Revision ID: 20261128_0001
Revises:
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "20261128_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Domain tables arrive in Phase 1.
    pass


def downgrade() -> None:
    pass
