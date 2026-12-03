"""Monthly leave accrual job.

  python -m app.scripts.leave_accrual --year 2026 --month 11
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models import Organization
from app.modules.leave import service as leave_service


async def run(year: int, month: int) -> None:
    async with SessionLocal() as db:
        orgs = (await db.scalars(select(Organization))).all()
        total = 0
        for org in orgs:
            n = await leave_service.monthly_accrual(
                db, organization_id=org.id, year=year, month=month
            )
            total += n
            print(f"org={org.code} accrued_rows={n}")
        print(f"total={total}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--month", type=int, required=True)
    args = p.parse_args()
    asyncio.run(run(args.year, args.month))


if __name__ == "__main__":
    main()
