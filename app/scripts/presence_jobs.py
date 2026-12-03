"""CLI jobs for presence promote + retention purge.

Run via cron / scheduler every minute (promote) and daily (purge):

  python -m app.scripts.presence_jobs promote
  python -m app.scripts.presence_jobs purge [--days 60]
"""

from __future__ import annotations

import argparse
import asyncio

from app.core.database import SessionLocal
from app.modules.presence import service as presence_service


async def run_promote() -> None:
    async with SessionLocal() as db:
        n = await presence_service.promote_exits(db)
        print(f"promoted={n}")


async def run_purge(days: int) -> None:
    async with SessionLocal() as db:
        n = await presence_service.purge_old_events(db, retention_days=days)
        print(f"purged_events={n} retention_days={days}")


def main() -> None:
    parser = argparse.ArgumentParser(description="KRTime presence jobs")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("promote", help="Promote POSSIBLE_EXIT → OUTSIDE_SUSPECTED")
    purge = sub.add_parser("purge", help="Delete old presence_events")
    purge.add_argument("--days", type=int, default=60)
    args = parser.parse_args()
    if args.cmd == "promote":
        asyncio.run(run_promote())
    elif args.cmd == "purge":
        asyncio.run(run_purge(args.days))


if __name__ == "__main__":
    main()
