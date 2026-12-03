"""Multi-branch live KPIs + shift coverage."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AttendanceSession,
    Employee,
    Office,
    PresenceAlert,
    PresenceSession,
    Shift,
)
from app.modules.presence import live_store


class BranchCoveragePerson(BaseModel):
    employee_id: str
    employee_code: str
    full_name: str
    status: str  # present | missing | outside | net_off


class BranchLiveOut(BaseModel):
    office_id: str
    office_name: str
    office_code: str
    expected: int
    present: int
    outside: int
    net_off: int
    open_alerts: int
    missing: int
    coverage: list[BranchCoveragePerson] = Field(default_factory=list)


class BranchesLiveResponse(BaseModel):
    generated_at: str
    branches: list[BranchLiveOut]


def _parse_weekly_off(raw: Any) -> set[int]:
    """Shift.weekly_off may be weekday ints 0=Mon..6=Sun or names."""
    out: set[int] = set()
    if not isinstance(raw, list):
        return out
    name_map = {
        "mon": 0,
        "tue": 1,
        "wed": 2,
        "thu": 3,
        "fri": 4,
        "sat": 5,
        "sun": 6,
    }
    for item in raw:
        if isinstance(item, int):
            out.add(item % 7)
        elif isinstance(item, str):
            key = item.strip().lower()[:3]
            if key in name_map:
                out.add(name_map[key])
            elif item.isdigit():
                out.add(int(item) % 7)
    return out


def _shift_covers_now(shift: Shift, now_local: time, weekday: int) -> bool:
    offs = _parse_weekly_off(shift.weekly_off)
    if weekday in offs:
        return False
    start = shift.start_time
    end = shift.end_time
    if shift.is_overnight or start > end:
        return now_local >= start or now_local <= end
    return start <= now_local <= end


def _office_now(office: Office) -> tuple[datetime, time, int]:
    try:
        tz = ZoneInfo(office.timezone or "Asia/Kolkata")
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("Asia/Kolkata")
    now = datetime.now(tz)
    return now, now.time().replace(microsecond=0), now.weekday()


async def branches_live(
    db: AsyncSession,
    *,
    organization_id: UUID,
    allowed_offices: set[UUID] | None,
    office_id: UUID | None = None,
    include_coverage: bool = True,
) -> BranchesLiveResponse:
    oq = select(Office).where(
        Office.organization_id == organization_id,
        Office.status == "active",
    )
    if office_id is not None:
        oq = oq.where(Office.id == office_id)
    elif allowed_offices is not None:
        if not allowed_offices:
            return BranchesLiveResponse(
                generated_at=datetime.now(UTC).isoformat(),
                branches=[],
            )
        oq = oq.where(Office.id.in_(allowed_offices))
    offices = list(await db.scalars(oq.order_by(Office.name)))
    if not offices:
        return BranchesLiveResponse(
            generated_at=datetime.now(UTC).isoformat(),
            branches=[],
        )

    office_ids = [o.id for o in offices]
    # Local calendar dates per office (avoid UTC midnight skew for present KPIs).
    office_local_dates = {o.id: _office_now(o)[0].date() for o in offices}
    local_dates = set(office_local_dates.values()) | {date.today()}

    employees = list(
        await db.scalars(
            select(Employee).where(
                Employee.organization_id == organization_id,
                Employee.employment_status == "active",
                Employee.primary_office_id.in_(office_ids),
            )
        )
    )
    shift_ids = {e.default_shift_id for e in employees if e.default_shift_id}
    shifts: dict[UUID, Shift] = {}
    if shift_ids:
        for s in await db.scalars(select(Shift).where(Shift.id.in_(shift_ids))):
            shifts[s.id] = s

    # OPEN = present now (do not rely solely on server-local work_date).
    open_sessions = list(
        await db.scalars(
            select(AttendanceSession).where(
                AttendanceSession.organization_id == organization_id,
                AttendanceSession.status == "OPEN",
                AttendanceSession.office_id.in_(office_ids),
                AttendanceSession.work_date.in_(local_dates),
            )
        )
    )
    present_by_office: dict[UUID, set[UUID]] = {oid: set() for oid in office_ids}
    for s in open_sessions:
        present_by_office.setdefault(s.office_id, set()).add(s.employee_id)

    # Live Valkey snapshots (fail-open → empty)
    live_rows = await live_store.list_live(organization_id)
    live_by_emp: dict[str, dict[str, Any]] = {}
    for row in live_rows:
        eid = row.get("employee_id")
        if eid:
            live_by_emp[str(eid)] = row

    # Fallback presence states from DB
    presence_rows = list(
        await db.scalars(
            select(PresenceSession).where(
                PresenceSession.organization_id == organization_id,
                PresenceSession.monitoring_active.is_(True),
                PresenceSession.office_id.in_(office_ids),
            )
        )
    )
    presence_by_emp: dict[UUID, PresenceSession] = {
        p.employee_id: p for p in presence_rows
    }

    alert_counts = dict(
        (
            await db.execute(
                select(PresenceAlert.office_id, func.count())
                .where(
                    PresenceAlert.organization_id == organization_id,
                    PresenceAlert.status == "OPEN",
                    PresenceAlert.office_id.in_(office_ids),
                )
                .group_by(PresenceAlert.office_id)
            )
        ).all()
    )

    emps_by_office: dict[UUID, list[Employee]] = {oid: [] for oid in office_ids}
    for e in employees:
        if e.primary_office_id in emps_by_office:
            emps_by_office[e.primary_office_id].append(e)

    branches: list[BranchLiveOut] = []
    for office in offices:
        _, now_t, weekday = _office_now(office)
        expected_emps: list[Employee] = []
        for e in emps_by_office.get(office.id, []):
            if e.default_shift_id and e.default_shift_id in shifts:
                if not _shift_covers_now(shifts[e.default_shift_id], now_t, weekday):
                    continue
            expected_emps.append(e)

        present_ids = present_by_office.get(office.id, set())
        outside = 0
        net_off = 0
        coverage: list[BranchCoveragePerson] = []

        for e in expected_emps:
            is_present = e.id in present_ids
            signal = None
            net = None
            hot = live_by_emp.get(str(e.id))
            if hot:
                signal = hot.get("signal")
                net = hot.get("net")
            elif e.id in presence_by_emp:
                ps = presence_by_emp[e.id]
                if ps.state in {"OUTSIDE_SUSPECTED", "POSSIBLE_EXIT"}:
                    signal = "OUTSIDE"
                elif ps.state == "LOCATION_UNAVAILABLE":
                    signal = "GPS_OFF"

            is_outside = signal in {"OUTSIDE", "GPS_OFF"} or (
                e.id in presence_by_emp
                and presence_by_emp[e.id].state
                in {"OUTSIDE_SUSPECTED", "POSSIBLE_EXIT"}
            )
            is_net_off = net == "OFF" or signal == "OFFLINE"
            if is_present and is_outside:
                outside += 1
            if is_present and is_net_off:
                net_off += 1

            if include_coverage:
                if not is_present:
                    status = "missing"
                elif is_net_off:
                    status = "net_off"
                elif is_outside:
                    status = "outside"
                else:
                    status = "present"
                coverage.append(
                    BranchCoveragePerson(
                        employee_id=str(e.id),
                        employee_code=e.employee_code,
                        full_name=e.full_name,
                        status=status,
                    )
                )

        # Also count present people not in "expected" (e.g. off-shift still checked in)
        present_count = len(present_ids)
        for eid in present_ids:
            if any(e.id == eid for e in expected_emps):
                continue
            hot = live_by_emp.get(str(eid))
            signal = hot.get("signal") if hot else None
            net = hot.get("net") if hot else None
            if signal in {"OUTSIDE", "GPS_OFF"}:
                outside += 1
            if net == "OFF" or signal == "OFFLINE":
                net_off += 1

        expected = len(expected_emps)
        missing = max(0, expected - len(present_ids & {e.id for e in expected_emps}))
        branches.append(
            BranchLiveOut(
                office_id=str(office.id),
                office_name=office.name,
                office_code=office.code,
                expected=expected,
                present=present_count,
                outside=outside,
                net_off=net_off,
                open_alerts=int(alert_counts.get(office.id, 0) or 0),
                missing=missing,
                coverage=coverage if include_coverage else [],
            )
        )

    return BranchesLiveResponse(
        generated_at=datetime.now(UTC).isoformat(),
        branches=branches,
    )
