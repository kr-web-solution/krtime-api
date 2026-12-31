"""Delete ALL tenant/app data. Keeps schema + alembic_version + permission catalog rows.

Usage:
  python -m app.scripts.wipe_all_data
"""

from __future__ import annotations

import asyncio

from sqlalchemy import text

from app.core.database import SessionLocal
from app.modules.rbac.service import sync_permission_catalog

# Keep migration history and global permission definitions.
_KEEP = frozenset({"alembic_version", "permissions"})


async def main() -> None:
    async with SessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    """
                    SELECT tablename
                    FROM pg_tables
                    WHERE schemaname = 'public'
                    ORDER BY tablename
                    """
                )
            )
        ).all()
        tables = [r[0] for r in rows if r[0] not in _KEEP]
        if not tables:
            print("No tables to wipe.")
            return

        # Disable FK checks via CASCADE truncate of all tenant tables.
        joined = ", ".join(f'"{t}"' for t in tables)
        print(f"Truncating {len(tables)} tables…")
        await db.execute(text(f"TRUNCATE TABLE {joined} RESTART IDENTITY CASCADE"))
        await sync_permission_catalog(db)
        await db.commit()
        print("Wipe complete — database is empty (permissions catalog restored).")
        print("Create a new organization via /signup, or run: python -m app.scripts.seed")


if __name__ == "__main__":
    asyncio.run(main())
