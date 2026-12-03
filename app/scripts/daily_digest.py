"""Notify org admins about late / missing-checkout sessions for a work date.

  python -m app.scripts.daily_digest [--date 2026-12-03]
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, date, datetime

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models import AttendanceSession, Organization, User, UserRole, Role
from app.modules.notifications import service as notif_service


async def run(work_date: date) -> None:
    async with SessionLocal() as db:
        orgs = (await db.scalars(select(Organization))).all()
        for org in orgs:
            late = (
                await db.scalars(
                    select(AttendanceSession).where(
                        AttendanceSession.organization_id == org.id,
                        AttendanceSession.work_date == work_date,
                        AttendanceSession.late_minutes.is_not(None),
                        AttendanceSession.late_minutes > 0,
                    )
                )
            ).all()
            missing = (
                await db.scalars(
                    select(AttendanceSession).where(
                        AttendanceSession.organization_id == org.id,
                        AttendanceSession.work_date == work_date,
                        AttendanceSession.status == "OPEN",
                    )
                )
            ).all()
            if not late and not missing:
                continue
            # Super-admin users in org
            admin_ids = (
                await db.scalars(
                    select(User.id)
                    .join(UserRole, UserRole.user_id == User.id)
                    .join(Role, Role.id == UserRole.role_id)
                    .where(
                        User.organization_id == org.id,
                        Role.is_super_admin.is_(True),
                        User.deleted_at.is_(None),
                    )
                )
            ).all()
            body = (
                f"{work_date.isoformat()}: {len(late)} late, "
                f"{len(missing)} still open (missing checkout)"
            )
            for uid in admin_ids:
                await notif_service.notify(
                    db,
                    user_id=uid,
                    organization_id=org.id,
                    kind="attendance.digest",
                    title="Daily attendance digest",
                    body=body,
                    data={
                        "work_date": work_date.isoformat(),
                        "late": len(late),
                        "open": len(missing),
                    },
                )
            print(f"org={org.code} notified={len(admin_ids)} late={len(late)} open={len(missing)}")
        await db.commit()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--date", type=str, default="")
    args = p.parse_args()
    d = date.fromisoformat(args.date) if args.date else datetime.now(UTC).date()
    asyncio.run(run(d))


if __name__ == "__main__":
    main()
