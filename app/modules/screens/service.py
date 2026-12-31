"""Precomputed screen payloads — UI renders; API does all math."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import (
    AttendanceSession,
    DeviceChangeRequest,
    Employee,
    LeaveRequest,
    Office,
    Organization,
    OvertimeRequest,
    PresenceAlert,
    PresenceSession,
    RegularizationRequest,
    Role,
    User,
)
from app.models.payroll import PayrollPeriod, PayrollRun
from app.models.payslip import Payslip
from app.modules.auth import service as auth_service
from app.modules.presence.service import geofence_payload
from app.modules.rbac.service import Actor, authorize, office_filter_for_permission
from app.modules.reports.branches import branches_live
from app.modules.screens import cache as screen_cache


async def _has(db: AsyncSession, actor: Actor, code: str) -> bool:
    from app.modules.rbac.service import ResourceCtx

    return await authorize(
        db,
        actor,
        code,
        ResourceCtx(organization_id=actor.organization_id, owner_employee_id=actor.employee_id),
    )


def _actor_cache_key(actor: Actor) -> str:
    """Scope BFF caches to the caller so permissions/office filters never leak."""
    return f"u={actor.user_id}"


async def owner_dashboard(
    db: AsyncSession,
    *,
    user: User,
    actor: Actor,
    work_date: date | None = None,
) -> dict[str, Any]:
    org_id = actor.organization_id
    d = work_date or date.today()
    pv = getattr(user, "permission_version", 0)
    scope = f"{_actor_cache_key(actor)}:pv={pv}:date={d.isoformat()}"
    cached = await screen_cache.get_cached(org_id, "owner-dashboard", scope)
    if cached:
        cached["cache_hit"] = True
        return cached

    # Screen payloads: return only fields the UI needs (minimize UUID leakage).
    me = await auth_service.me_payload(db, user)
    org = None
    if await _has(db, actor, "org.view"):
        org_row = await db.get(Organization, org_id)
        if org_row:
            # Name + code only — org UUID is already in the session (/auth/me).
            org = {"name": org_row.name, "code": org_row.code}

    offices: list[dict[str, Any]] = []
    if await _has(db, actor, "offices.view"):
        allowed = await office_filter_for_permission(db, actor, "offices.view")
        q = select(Office).where(
            Office.organization_id == org_id,
            Office.status == "active",
            Office.deleted_at.is_(None),
        )
        if allowed is not None:
            if not allowed:
                offices = []
            else:
                q = q.where(Office.id.in_(allowed))
                offices = [
                    {"id": str(o.id), "name": o.name, "code": o.code}
                    for o in await db.scalars(q.order_by(Office.name))
                ]
        else:
            offices = [
                {"id": str(o.id), "name": o.name, "code": o.code}
                for o in await db.scalars(q.order_by(Office.name))
            ]

    emp_count = 0
    emp_by_office: dict[str, int] = {}
    if await _has(db, actor, "employees.view"):
        allowed = await office_filter_for_permission(db, actor, "employees.view")
        emp_base = (
            Employee.organization_id == org_id,
            Employee.employment_status == "active",
            Employee.deleted_at.is_(None),
        )
        cq = select(func.count()).select_from(Employee).where(*emp_base)
        hq = select(Employee.primary_office_id, func.count()).where(*emp_base).group_by(
            Employee.primary_office_id
        )
        if allowed is not None:
            if allowed:
                cq = cq.where(Employee.primary_office_id.in_(allowed))
                hq = hq.where(Employee.primary_office_id.in_(allowed))
            else:
                cq = cq.where(False)  # type: ignore[arg-type]
                hq = hq.where(False)  # type: ignore[arg-type]
        emp_count = await db.scalar(cq) or 0
        for oid, n in await db.execute(hq):
            emp_by_office[str(oid) if oid else ""] = int(n)

    role_count = 0
    if await _has(db, actor, "roles.view"):
        role_count = (
            await db.scalar(
                select(func.count()).select_from(Role).where(Role.organization_id == org_id)
            )
            or 0
        )

    live_count = 0
    present_today = 0
    branch_kpis: list[dict[str, Any]] = []
    if await _has(db, actor, "attendance.view"):
        allowed = await office_filter_for_permission(db, actor, "attendance.view")
        live_q = select(func.count()).select_from(AttendanceSession).where(
            AttendanceSession.organization_id == org_id,
            AttendanceSession.status == "OPEN",
        )
        if allowed is not None:
            if allowed:
                live_q = live_q.where(AttendanceSession.office_id.in_(allowed))
            else:
                live_q = live_q.where(False)  # type: ignore[arg-type]
        live_count = await db.scalar(live_q) or 0

        today_q = select(func.count()).select_from(AttendanceSession).where(
            AttendanceSession.organization_id == org_id,
            AttendanceSession.work_date == d,
            AttendanceSession.check_in_at.is_not(None),
        )
        if allowed is not None and allowed:
            today_q = today_q.where(AttendanceSession.office_id.in_(allowed))
        elif allowed is not None:
            today_q = today_q.where(False)  # type: ignore[arg-type]
        present_today = await db.scalar(today_q) or 0

        br = await branches_live(
            db,
            organization_id=org_id,
            allowed_offices=allowed,
            include_coverage=False,
        )
        branch_kpis = [b.model_dump() for b in br.branches]

    pending_leave = 0
    if await _has(db, actor, "leave.approve"):
        pending_leave = (
            await db.scalar(
                select(func.count())
                .select_from(LeaveRequest)
                .where(
                    LeaveRequest.organization_id == org_id,
                    LeaveRequest.status == "PENDING",
                )
            )
            or 0
        )

    pending_reg = 0
    if await _has(db, actor, "regularization.approve"):
        pending_reg = (
            await db.scalar(
                select(func.count())
                .select_from(RegularizationRequest)
                .where(
                    RegularizationRequest.organization_id == org_id,
                    RegularizationRequest.status == "PENDING",
                )
            )
            or 0
        )

    pending_devices = 0
    if me.get("is_super_admin") or await _has(db, actor, "devices.approve"):
        pending_devices = (
            await db.scalar(
                select(func.count())
                .select_from(DeviceChangeRequest)
                .where(
                    DeviceChangeRequest.organization_id == org_id,
                    DeviceChangeRequest.status == "PENDING",
                )
            )
            or 0
        )

    open_presence_alerts = 0
    if await _has(db, actor, "presence.view"):
        open_presence_alerts = (
            await db.scalar(
                select(func.count())
                .select_from(PresenceAlert)
                .where(
                    PresenceAlert.organization_id == org_id,
                    PresenceAlert.status == "OPEN",
                )
            )
            or 0
        )

    # Precomputed company rows (same math the UI used to do client-side)
    by_office = {b["office_id"]: b for b in branch_kpis}

    company_rows = []
    for o in offices:
        b = by_office.get(o["id"], {})
        expected = int(b.get("expected") or emp_by_office.get(o["id"], 0))
        present = int(b.get("present") or 0)
        missing = int(b.get("missing") or max(0, expected - present))
        coverage_pct = round((present / expected) * 100) if expected else 0
        company_rows.append(
            {
                "office_id": o["id"],
                "office_name": o["name"],
                "office_code": o["code"],
                "headcount": emp_by_office.get(o["id"], 0),
                "expected": expected,
                "present": present,
                "missing": missing,
                "outside": int(b.get("outside") or 0),
                "net_off": int(b.get("net_off") or 0),
                "open_alerts": int(b.get("open_alerts") or 0),
                "coverage_pct": coverage_pct,
            }
        )

    totals = {
        "offices": len(offices),
        "employees": emp_count,
        "roles": role_count,
        "live_checked_in": live_count,
        "present_today": present_today,
        "pending_leave": pending_leave,
        "pending_regularization": pending_reg,
        "pending_devices": pending_devices,
        "open_presence_alerts": open_presence_alerts,
        "coverage_pct": (
            round(
                (
                    sum(r["present"] for r in company_rows)
                    / max(1, sum(r["expected"] for r in company_rows))
                )
                * 100
            )
            if company_rows
            else 0
        ),
    }

    live_preview: list[dict[str, Any]] = []
    if await _has(db, actor, "attendance.view"):
        allowed = await office_filter_for_permission(db, actor, "attendance.view")
        lq = (
            select(AttendanceSession)
            .where(
                AttendanceSession.organization_id == org_id,
                AttendanceSession.status == "OPEN",
            )
            .order_by(AttendanceSession.check_in_at.desc())
            .limit(12)
        )
        if allowed is not None:
            if allowed:
                lq = lq.where(AttendanceSession.office_id.in_(allowed))
            else:
                lq = lq.where(False)  # type: ignore[arg-type]
        live_rows = list(await db.scalars(lq))
        emp_ids = {s.employee_id for s in live_rows}
        emp_map: dict[UUID, Employee] = {}
        if emp_ids:
            for e in await db.scalars(select(Employee).where(Employee.id.in_(emp_ids))):
                emp_map[e.id] = e
        office_name = {o["id"]: o["name"] for o in offices}
        live_preview = [
            {
                # No session/employee UUIDs — preview is display-only.
                "full_name": emp_map[s.employee_id].full_name if s.employee_id in emp_map else "",
                "employee_code": (
                    emp_map[s.employee_id].employee_code if s.employee_id in emp_map else ""
                ),
                "office_id": str(s.office_id),
                "office_name": office_name.get(str(s.office_id), ""),
                "check_in_at": s.check_in_at.isoformat() if s.check_in_at else None,
                "check_in_assurance": s.check_in_assurance,
                "status": s.status,
            }
            for s in live_rows
        ]
        live_by_office: dict[str, int] = {}
        for s in live_rows:
            oid = str(s.office_id)
            live_by_office[oid] = live_by_office.get(oid, 0) + 1
        for company_row in company_rows:
            company_row["live_count"] = live_by_office.get(str(company_row["office_id"]), 0)

    payload = {
        "date": d.isoformat(),
        "generated_at": datetime.now(UTC).isoformat(),
        "cache_hit": False,
        "me": me,
        "organization": org,
        "totals": totals,
        "company_rows": company_rows,
        "live_preview": live_preview,
        "pending": {
            "leave": pending_leave,
            "regularization": pending_reg,
            "devices": pending_devices,
            "presence_alerts": open_presence_alerts,
        },
    }
    await screen_cache.set_cached(org_id, "owner-dashboard", scope, payload, ttl=10)
    return payload


async def attendance_live(
    db: AsyncSession,
    *,
    actor: Actor,
    office_id: UUID | None = None,
) -> dict[str, Any]:
    org_id = actor.organization_id
    scope = f"{_actor_cache_key(actor)}:office={office_id or 'all'}"
    cached = await screen_cache.get_cached(org_id, "attendance-live", scope)
    if cached:
        cached["cache_hit"] = True
        return cached

    allowed = await office_filter_for_permission(db, actor, "attendance.view")
    if office_id and allowed is not None and office_id not in allowed:
        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "sessions": [],
            "branches": [],
            "alerts": [],
            "kpis": {"open": 0, "alerts": 0},
        }

    sessions_rows: list[AttendanceSession] = []
    sq = select(AttendanceSession).where(
        AttendanceSession.organization_id == org_id,
        AttendanceSession.status == "OPEN",
    )
    if office_id:
        sq = sq.where(AttendanceSession.office_id == office_id)
        sessions_rows = list(await db.scalars(sq.order_by(AttendanceSession.check_in_at.desc())))
    elif allowed is not None:
        if allowed:
            sq = sq.where(AttendanceSession.office_id.in_(allowed))
            sessions_rows = list(
                await db.scalars(sq.order_by(AttendanceSession.check_in_at.desc()))
            )
    else:
        sessions_rows = list(await db.scalars(sq.order_by(AttendanceSession.check_in_at.desc())))

    emp_ids = {s.employee_id for s in sessions_rows}
    emp_map: dict[UUID, Employee] = {}
    if emp_ids:
        for e in await db.scalars(select(Employee).where(Employee.id.in_(emp_ids))):
            emp_map[e.id] = e

    sessions = [
        {
            "id": str(s.id),
            "employee_id": str(s.employee_id),
            "employee_code": (
                emp_map[s.employee_id].employee_code if s.employee_id in emp_map else ""
            ),
            "full_name": emp_map[s.employee_id].full_name if s.employee_id in emp_map else "",
            "office_id": str(s.office_id),
            "check_in_at": s.check_in_at.isoformat() if s.check_in_at else None,
            "check_in_assurance": s.check_in_assurance,
            "status": s.status,
            "work_date": s.work_date.isoformat() if s.work_date else None,
        }
        for s in sessions_rows
    ]

    br = await branches_live(
        db,
        organization_id=org_id,
        allowed_offices=allowed,
        office_id=office_id,
        include_coverage=True,
    )

    alerts: list[dict[str, Any]] = []
    if await _has(db, actor, "presence.view"):
        aq = select(PresenceAlert).where(
            PresenceAlert.organization_id == org_id,
            PresenceAlert.status == "OPEN",
        )
        if office_id:
            aq = aq.where(PresenceAlert.office_id == office_id)
        elif allowed is not None and allowed:
            aq = aq.where(PresenceAlert.office_id.in_(allowed))
        for a in await db.scalars(aq.order_by(PresenceAlert.created_at.desc()).limit(50)):
            alerts.append(
                {
                    "id": str(a.id),
                    "alert_code": a.alert_code,
                    "office_id": str(a.office_id) if a.office_id else None,
                    "employee_id": str(a.employee_id) if getattr(a, "employee_id", None) else None,
                }
            )

    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "cache_hit": False,
        "office_id": str(office_id) if office_id else None,
        "sessions": sessions,
        "branches": [b.model_dump() for b in br.branches],
        "alerts": alerts,
        "kpis": {
            "open": len(sessions),
            "alerts": len(alerts),
            "expected": sum(b.expected for b in br.branches),
            "present": sum(b.present for b in br.branches),
            "missing": sum(b.missing for b in br.branches),
        },
    }
    await screen_cache.set_cached(org_id, "attendance-live", scope, payload, ttl=8)
    return payload


async def hr_desk(db: AsyncSession, *, actor: Actor) -> dict[str, Any]:
    org_id = actor.organization_id
    scope = _actor_cache_key(actor)
    cached = await screen_cache.get_cached(org_id, "hr-desk", scope)
    if cached:
        cached["cache_hit"] = True
        return cached

    leave_rows = []
    if await _has(db, actor, "leave.approve") or await _has(db, actor, "leave.view"):
        for r in await db.scalars(
            select(LeaveRequest)
            .where(
                LeaveRequest.organization_id == org_id,
                LeaveRequest.status == "PENDING",
            )
            .order_by(LeaveRequest.created_at.desc())
            .limit(40)
        ):
            leave_rows.append(
                {
                    "id": str(r.id),
                    "employee_id": str(r.employee_id),
                    "status": r.status,
                    "start_date": r.from_date.isoformat() if r.from_date else None,
                    "end_date": r.to_date.isoformat() if getattr(r, "to_date", None) else None,
                }
            )

    reg_rows = []
    if await _has(db, actor, "regularization.approve"):
        for rr in await db.scalars(
            select(RegularizationRequest)
            .where(
                RegularizationRequest.organization_id == org_id,
                RegularizationRequest.status == "PENDING",
            )
            .order_by(RegularizationRequest.created_at.desc())
            .limit(40)
        ):
            reg_rows.append(
                {
                    "id": str(rr.id),
                    "employee_id": str(rr.employee_id),
                    "status": rr.status,
                    "work_date": (
                        rr.work_date.isoformat() if getattr(rr, "work_date", None) else None
                    ),
                }
            )

    ot_rows = []
    if await _has(db, actor, "overtime.approve") or await _has(db, actor, "regularization.approve"):
        for otr in await db.scalars(
            select(OvertimeRequest)
            .where(
                OvertimeRequest.organization_id == org_id,
                OvertimeRequest.status == "PENDING",
            )
            .order_by(OvertimeRequest.created_at.desc())
            .limit(40)
        ):
            ot_rows.append(
                {
                    "id": str(otr.id),
                    "employee_id": str(otr.employee_id),
                    "status": otr.status,
                }
            )

    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "cache_hit": False,
        "counts": {
            "leave": len(leave_rows),
            "regularization": len(reg_rows),
            "overtime": len(ot_rows),
        },
        "leave_queue": leave_rows,
        "regularization_queue": reg_rows,
        "overtime_queue": ot_rows,
    }
    await screen_cache.set_cached(org_id, "hr-desk", scope, payload, ttl=15)
    return payload


async def people_screen(
    db: AsyncSession,
    *,
    actor: Actor,
    office_id: UUID | None = None,
) -> dict[str, Any]:
    org_id = actor.organization_id
    scope = f"{_actor_cache_key(actor)}:office={office_id or 'all'}"
    cached = await screen_cache.get_cached(org_id, "people", scope)
    if cached:
        cached["cache_hit"] = True
        return cached

    allowed = await office_filter_for_permission(db, actor, "employees.view")
    q = select(Employee).where(
        Employee.organization_id == org_id,
        Employee.deleted_at.is_(None),
    )
    if office_id:
        q = q.where(Employee.primary_office_id == office_id)
    elif allowed is not None:
        if not allowed:
            payload: dict[str, Any] = {
                "generated_at": datetime.now(UTC).isoformat(),
                "employees": [],
                "total": 0,
            }
            return payload
        q = q.where(Employee.primary_office_id.in_(allowed))

    rows = list(await db.scalars(q.order_by(Employee.full_name).limit(1000)))
    employees = [
        {
            "id": str(e.id),
            "employee_code": e.employee_code,
            "full_name": e.full_name,
            "employment_status": e.employment_status,
            "employment_type": e.employment_type,
            "primary_office_id": str(e.primary_office_id) if e.primary_office_id else None,
            "default_shift_id": str(e.default_shift_id) if e.default_shift_id else None,
            "wage_model": getattr(e, "wage_model", None) or "monthly",
            "phone": e.phone,
            "email": e.email,
        }
        for e in rows
    ]
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "cache_hit": False,
        "office_id": str(office_id) if office_id else None,
        "total": len(employees),
        "employees": employees,
    }
    await screen_cache.set_cached(org_id, "people", scope, payload, ttl=20)
    return payload


async def payroll_screen(
    db: AsyncSession,
    *,
    actor: Actor,
    period_id: UUID | None = None,
) -> dict[str, Any]:
    org_id = actor.organization_id
    scope = f"period={period_id or 'latest'}"
    cached = await screen_cache.get_cached(org_id, "payroll", scope)
    if cached:
        cached["cache_hit"] = True
        return cached

    periods = list(
        await db.scalars(
            select(PayrollPeriod)
            .where(PayrollPeriod.organization_id == org_id)
            .order_by(PayrollPeriod.start_date.desc())
            .limit(12)
        )
    )
    period = None
    if period_id:
        period = await db.get(PayrollPeriod, period_id)
    elif periods:
        period = periods[0]

    runs = []
    if period:
        for r in await db.scalars(
            select(PayrollRun)
            .where(PayrollRun.period_id == period.id)
            .order_by(PayrollRun.created_at.desc())
        ):
            runs.append(
                {
                    "id": str(r.id),
                    "status": r.status,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
            )

    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "cache_hit": False,
        "periods": [
            {
                "id": str(p.id),
                "name": getattr(p, "name", None) or f"{p.start_date} → {p.end_date}",
                "start_date": p.start_date.isoformat(),
                "end_date": p.end_date.isoformat(),
                "status": getattr(p, "status", None),
            }
            for p in periods
        ],
        "period": (
            {
                "id": str(period.id),
                "start_date": period.start_date.isoformat(),
                "end_date": period.end_date.isoformat(),
                "status": getattr(period, "status", None),
            }
            if period
            else None
        ),
        "runs": runs,
        "summary": {
            "period_count": len(periods),
            "run_count": len(runs),
            "latest_run_status": runs[0]["status"] if runs else None,
        },
    }
    await screen_cache.set_cached(org_id, "payroll", scope, payload, ttl=20)
    return payload


async def employee_home(db: AsyncSession, *, user: User, actor: Actor) -> dict[str, Any]:
    """Mobile / employee home — single payload."""
    org_id = actor.organization_id
    emp = await db.scalar(select(Employee).where(Employee.user_id == user.id))
    scope = f"emp={emp.id if emp else 'none'}"
    cached = await screen_cache.get_cached(org_id, "employee-home", scope)
    if cached:
        cached["cache_hit"] = True
        return cached

    today = None
    presence = None
    on_break = False
    open_break = None
    if emp:
        row = await db.scalar(
            select(AttendanceSession)
            .where(
                AttendanceSession.employee_id == emp.id,
                AttendanceSession.status == "OPEN",
            )
            .order_by(AttendanceSession.check_in_at.desc())
            .limit(1)
        )
        if row is None:
            row = await db.scalar(
                select(AttendanceSession)
                .where(
                    AttendanceSession.employee_id == emp.id,
                    AttendanceSession.work_date == date.today(),
                )
                .order_by(AttendanceSession.created_at.desc())
                .limit(1)
            )
        if row:
            today = {
                "id": str(row.id),
                "status": row.status,
                "work_date": row.work_date.isoformat() if row.work_date else None,
                "check_in_at": row.check_in_at.isoformat() if row.check_in_at else None,
                "check_out_at": row.check_out_at.isoformat() if row.check_out_at else None,
                "assurance": row.check_in_assurance,
            }
            # Open break if model exists
            try:
                from app.models.workforce import BreakEvent

                br = await db.scalar(
                    select(BreakEvent)
                    .where(
                        BreakEvent.attendance_session_id == row.id,
                        BreakEvent.ended_at.is_(None),
                    )
                    .order_by(BreakEvent.started_at.desc())
                    .limit(1)
                )
                if br:
                    on_break = True
                    open_break = {
                        "id": str(br.id),
                        "started_at": br.started_at.isoformat(),
                        "paid": br.paid,
                    }
            except Exception:  # noqa: BLE001
                pass

        ps = await db.scalar(
            select(PresenceSession)
            .where(
                PresenceSession.employee_id == emp.id,
                PresenceSession.monitoring_active.is_(True),
            )
            .order_by(PresenceSession.created_at.desc())
            .limit(1)
        )
        if ps:
            office = await db.get(Office, ps.office_id)
            presence = {
                "id": str(ps.id),
                "state": ps.state,
                "state_since": ps.state_since.isoformat(),
                "monitoring_active": ps.monitoring_active,
                "geofence": geofence_payload(office) if office else None,
            }

    payslip_count = 0
    task_open = 0
    schedule_today = None
    if emp:
        payslip_count = (
            await db.scalar(
                select(func.count()).select_from(Payslip).where(Payslip.employee_id == emp.id)
            )
            or 0
        )
        try:
            from app.models.workforce import RosterAssignment, TaskAssignment

            ra = await db.scalar(
                select(RosterAssignment).where(
                    RosterAssignment.employee_id == emp.id,
                    RosterAssignment.work_date == date.today(),
                )
            )
            if ra:
                schedule_today = {
                    "id": str(ra.id),
                    "shift_id": str(ra.shift_id) if ra.shift_id else None,
                    "office_id": str(ra.office_id) if ra.office_id else None,
                    "status": ra.status,
                }
            task_open = (
                await db.scalar(
                    select(func.count())
                    .select_from(TaskAssignment)
                    .where(
                        TaskAssignment.employee_id == emp.id,
                        TaskAssignment.status.in_(("OPEN", "IN_PROGRESS")),
                    )
                )
                or 0
            )
        except Exception:  # noqa: BLE001
            pass

    settings = get_settings()
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "cache_hit": False,
        "today_session": today,
        "presence": presence,
        "on_break": on_break,
        "open_break": open_break,
        "schedule_today": schedule_today,
        "open_tasks": task_open,
        "payslip_count": payslip_count,
        "min_app_version": settings.min_app_version,
        "server_time": datetime.now(UTC).isoformat(),
        "employee_id": str(emp.id) if emp else None,
        "full_name": emp.full_name if emp else user.full_name,
    }
    await screen_cache.set_cached(org_id, "employee-home", scope, payload, ttl=8)
    return payload
