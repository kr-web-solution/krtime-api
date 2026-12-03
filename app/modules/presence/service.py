"""Presence monitoring service: start/close, ingest events, promote, purge."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AttendanceSession,
    ConsentNotice,
    ConsentRecord,
    Employee,
    Office,
    PresenceAlert,
    PresenceEvent,
    PresenceSession,
    Role,
    RolePermission,
    User,
    UserRole,
)
from app.modules.audit.service import write_audit
from app.modules.presence.state_machine import apply_event, close_session, promote_possible_exit

DISCLAIMER = (
    "May be caused by GPS drift, battery saver, or location settings — "
    "not automatic misconduct."
)

# No presence event for this long → OFFLINE / HEARTBEAT_MISSED (~2× 20s Android ping).
HEARTBEAT_STALE_SECONDS = 45


async def has_monitoring_consent(
    db: AsyncSession, *, employee_id: UUID, organization_id: UUID
) -> bool:
    notice = await db.scalar(
        select(ConsentNotice).where(
            ConsentNotice.organization_id == organization_id,
            ConsentNotice.consent_type == "monitoring",
            ConsentNotice.is_current.is_(True),
        )
    )
    # No published monitoring notice → presence monitoring stays off.
    if notice is None:
        return False
    record = await db.scalar(
        select(ConsentRecord).where(
            ConsentRecord.employee_id == employee_id,
            ConsentRecord.consent_type == "monitoring",
            ConsentRecord.version == notice.version,
        )
    )
    return record is not None


async def monitoring_enabled_for_office(
    db: AsyncSession, office_id: UUID
) -> tuple[bool, Office | None]:
    office = await db.get(Office, office_id)
    if office is None:
        return False, None
    # Production default OFF — enable explicitly per office policy.
    enabled = bool((office.policy or {}).get("monitoring_enabled", False))
    return enabled, office


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    from math import asin, cos, radians, sin, sqrt

    r = 6371000.0
    dlat = radians(lat2 - lat1)
    dlng = radians(lng2 - lng1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2
    return 2 * r * asin(sqrt(a))


async def _office_distance_m(
    db: AsyncSession, *, office_id: UUID, lat: float, lng: float
) -> tuple[float, float] | None:
    office = await db.get(Office, office_id)
    if office is None or office.lat is None or office.lng is None:
        return None
    dist = _haversine_m(float(lat), float(lng), float(office.lat), float(office.lng))
    radius = float(office.geofence_radius_m or 100)
    return dist, radius


async def _manager_user_ids_for_office(
    db: AsyncSession, *, organization_id: UUID, office_id: UUID
) -> list[UUID]:
    """Users with presence.view scoped to this office (or org-wide / super-admin)."""
    today = date.today()
    rows = (
        await db.execute(
            select(
                UserRole.user_id,
                UserRole.scope_type,
                UserRole.scope_office_id,
                Role.is_super_admin,
            )
            .join(Role, Role.id == UserRole.role_id)
            .outerjoin(
                RolePermission,
                and_(
                    RolePermission.role_id == Role.id,
                    RolePermission.permission_code == "presence.view",
                ),
            )
            .where(
                Role.organization_id == organization_id,
                Role.is_active.is_(True),
                UserRole.effective_from <= today,
                (UserRole.effective_to.is_(None)) | (UserRole.effective_to >= today),
                (Role.is_super_admin.is_(True))
                | (RolePermission.permission_code.is_not(None)),
            )
        )
    ).all()
    out: set[UUID] = set()
    for user_id, scope_type, scope_office_id, is_sa in rows:
        if is_sa or scope_type == "ORGANIZATION":
            out.add(user_id)
        elif scope_type == "OFFICE" and scope_office_id == office_id:
            out.add(user_id)
    return list(out)


async def _notify_geofence_managers(
    db: AsyncSession,
    *,
    session: PresenceSession,
    alert_code: str,
    message: str,
) -> None:
    if alert_code not in {"OUTSIDE_SUSPECTED", "OUTSIDE_GEOFENCE"}:
        return
    from app.core.mailer import send_email, smtp_configured
    from app.modules.notifications import service as notif_service

    emp = await db.get(Employee, session.employee_id)
    office = await db.get(Office, session.office_id)
    emp_name = emp.full_name if emp else "Employee"
    office_name = office.name if office else "Office"
    title = f"Left geofence · {office_name}"
    body = f"{emp_name}: {message}"
    manager_ids = await _manager_user_ids_for_office(
        db, organization_id=session.organization_id, office_id=session.office_id
    )
    # Don't notify the employee about themselves if they somehow have presence.view.
    if emp and emp.user_id:
        manager_ids = [uid for uid in manager_ids if uid != emp.user_id]
    for uid in manager_ids:
        await notif_service.notify(
            db,
            user_id=uid,
            organization_id=session.organization_id,
            kind="presence.left_geofence",
            title=title,
            body=body,
            data={
                "alert_code": alert_code,
                "office_id": str(session.office_id),
                "employee_id": str(session.employee_id),
                "presence_session_id": str(session.id),
            },
        )
    if smtp_configured() and manager_ids:
        users = list(
            await db.scalars(select(User).where(User.id.in_(manager_ids)))
        )
        subject = f"[KRTime] {title}"
        text = (
            f"{body}\n\n"
            f"{DISCLAIMER}\n"
            f"Review in Admin → Live tracking.\n"
        )
        for u in users:
            if u.email:
                try:
                    await send_email(to=u.email, subject=subject, body_text=text)
                except Exception:  # noqa: BLE001
                    pass


async def _open_alert_once(
    db: AsyncSession,
    *,
    session: PresenceSession,
    alert_code: str,
    severity: str,
    message: str,
    details: dict | None = None,
) -> None:
    existing = await db.scalar(
        select(PresenceAlert.id).where(
            PresenceAlert.presence_session_id == session.id,
            PresenceAlert.alert_code == alert_code,
            PresenceAlert.status == "OPEN",
        )
    )
    if existing:
        return
    db.add(
        PresenceAlert(
            presence_session_id=session.id,
            organization_id=session.organization_id,
            office_id=session.office_id,
            employee_id=session.employee_id,
            alert_code=alert_code,
            severity=severity,
            message=message,
            disclaimer=DISCLAIMER,
            status="OPEN",
            details=details or {},
        )
    )
    await db.flush()
    await _notify_geofence_managers(
        db, session=session, alert_code=alert_code, message=message
    )


async def _maybe_geofence_alert(
    db: AsyncSession,
    *,
    session: PresenceSession,
    event_type: str,
    lat: float | None,
    lng: float | None,
) -> None:
    """Open an alert immediately when GPS is outside office radius."""
    if lat is None or lng is None:
        return
    if event_type not in {"EXIT", "DWELL", "ENTER"}:
        return
    measured = await _office_distance_m(db, office_id=session.office_id, lat=lat, lng=lng)
    if measured is None:
        return
    dist, radius = measured
    if dist <= radius * 1.15:
        return
    await _open_alert_once(
        db,
        session=session,
        alert_code="OUTSIDE_GEOFENCE",
        severity="WARN",
        message=f"Employee appears outside geofence (~{int(dist)}m from office, radius {int(radius)}m).",
        details={"distance_m": round(dist, 1), "radius_m": radius, "lat": lat, "lng": lng},
    )


async def _maybe_location_unavailable_alert(
    db: AsyncSession, *, session: PresenceSession
) -> None:
    await _open_alert_once(
        db,
        session=session,
        alert_code="LOCATION_UNAVAILABLE",
        severity="WARN",
        message="Employee phone location is off or unavailable while checked in.",
        details={"reason": "gps_or_permission_off"},
    )


async def _dismiss_open_alerts(
    db: AsyncSession,
    *,
    session: PresenceSession,
    alert_codes: set[str],
    note: str,
) -> None:
    rows = (
        await db.scalars(
            select(PresenceAlert).where(
                PresenceAlert.presence_session_id == session.id,
                PresenceAlert.status == "OPEN",
                PresenceAlert.alert_code.in_(list(alert_codes)),
            )
        )
    ).all()
    for alert in rows:
        alert.status = "DISMISSED"
        alert.review_note = note


async def _auto_resolve_after_event(
    db: AsyncSession,
    *,
    session: PresenceSession,
    event_type: str,
    lat: float | None,
    lng: float | None,
) -> None:
    """Clear loss alerts when the phone phones home again."""
    # Any accepted event proves connectivity / app alive
    await _dismiss_open_alerts(
        db,
        session=session,
        alert_codes={"HEARTBEAT_MISSED"},
        note="Auto-dismissed: presence heartbeat resumed",
    )
    if event_type == "LOCATION_UNAVAILABLE":
        return
    if lat is None or lng is None:
        return
    # Fresh GPS → location is available again
    await _dismiss_open_alerts(
        db,
        session=session,
        alert_codes={"LOCATION_UNAVAILABLE"},
        note="Auto-dismissed: GPS signal restored",
    )
    measured = await _office_distance_m(db, office_id=session.office_id, lat=lat, lng=lng)
    if measured is None:
        return
    dist, radius = measured
    if dist <= radius * 1.15:
        await _dismiss_open_alerts(
            db,
            session=session,
            alert_codes={"OUTSIDE_GEOFENCE", "OUTSIDE_SUSPECTED"},
            note="Auto-dismissed: back inside geofence",
        )


async def maybe_start_presence(
    db: AsyncSession,
    *,
    attendance_session: AttendanceSession,
) -> PresenceSession | None:
    enabled, office = await monitoring_enabled_for_office(db, attendance_session.office_id)
    if not enabled or office is None:
        return None
    if not await has_monitoring_consent(
        db,
        employee_id=attendance_session.employee_id,
        organization_id=attendance_session.organization_id,
    ):
        return None
    existing = await db.scalar(
        select(PresenceSession).where(
            PresenceSession.attendance_session_id == attendance_session.id
        )
    )
    if existing:
        await refresh_live_snapshot(db, session=existing, last_event_type=None)
        return existing
    now = datetime.now(UTC)
    row = PresenceSession(
        attendance_session_id=attendance_session.id,
        organization_id=attendance_session.organization_id,
        employee_id=attendance_session.employee_id,
        office_id=attendance_session.office_id,
        state="INSIDE",
        state_since=now,
        last_event_at=now,
        monitoring_active=True,
    )
    db.add(row)
    await db.flush()
    await refresh_live_snapshot(db, session=row, last_event_type=None)
    return row


async def close_presence_for_attendance(
    db: AsyncSession, *, attendance_session_id: UUID
) -> PresenceSession | None:
    row = await db.scalar(
        select(PresenceSession).where(
            PresenceSession.attendance_session_id == attendance_session_id
        )
    )
    if row is None:
        return None
    tr = close_session(row.state)
    if tr.changed:
        row.state = tr.new_state
        row.state_since = datetime.now(UTC)
        row.monitoring_active = False
    else:
        row.monitoring_active = False
    from app.modules.presence import live_store

    await live_store.remove_live(
        organization_id=row.organization_id,
        presence_session_id=row.id,
        attendance_session_id=attendance_session_id,
    )
    return row


async def ingest_events(
    db: AsyncSession,
    *,
    employee_id: UUID,
    organization_id: UUID,
    events: list[dict],
) -> list[dict]:
    results: list[dict] = []
    for ev in events:
        client_id = str(ev["client_event_id"])
        existing = await db.scalar(
            select(PresenceEvent).where(PresenceEvent.client_event_id == client_id)
        )
        if existing is not None:
            results.append(
                {
                    "client_event_id": client_id,
                    "status": "duplicate",
                    "presence_session_id": str(existing.presence_session_id),
                }
            )
            continue

        session = await db.get(PresenceSession, UUID(str(ev["presence_session_id"])))
        if session is None or session.employee_id != employee_id:
            raise HTTPException(status_code=404, detail="Presence session not found")
        if session.organization_id != organization_id:
            raise HTTPException(status_code=403, detail="Forbidden")
        if session.state == "SESSION_CLOSED" or not session.monitoring_active:
            raise HTTPException(status_code=400, detail="Presence session closed")

        # Consent + policy must still hold
        enabled, _office = await monitoring_enabled_for_office(db, session.office_id)
        if not enabled:
            raise HTTPException(status_code=403, detail="Monitoring disabled for office")
        if not await has_monitoring_consent(
            db, employee_id=employee_id, organization_id=organization_id
        ):
            raise HTTPException(status_code=403, detail="CONSENT_REQUIRED")

        event_type = str(ev["event_type"]).upper()
        lat_v = ev.get("lat")
        lng_v = ev.get("lng")
        lat_f = float(lat_v) if lat_v is not None else None
        lng_f = float(lng_v) if lng_v is not None else None

        # Server-side geofence truth: never trust client DWELL if coords are outside.
        if (
            event_type in {"DWELL", "ENTER"}
            and lat_f is not None
            and lng_f is not None
        ):
            measured = await _office_distance_m(
                db, office_id=session.office_id, lat=lat_f, lng=lng_f
            )
            if measured is not None:
                dist, radius = measured
                if dist > radius * 1.15:
                    event_type = "EXIT"

        tr = apply_event(session.state, event_type)
        now = datetime.now(UTC)
        occurred = ev.get("occurred_at")
        if isinstance(occurred, str):
            occurred_at = datetime.fromisoformat(occurred.replace("Z", "+00:00"))
        elif isinstance(occurred, datetime):
            occurred_at = occurred
        else:
            occurred_at = now

        db.add(
            PresenceEvent(
                presence_session_id=session.id,
                client_event_id=client_id,
                event_type=event_type,
                lat=lat_v,
                lng=lng_v,
                accuracy_m=ev.get("accuracy_m"),
                occurred_at=occurred_at,
                received_at=now,
                meta={"transition": tr.reason},
            )
        )
        if tr.changed:
            session.state = tr.new_state
            session.state_since = now
        session.last_event_at = now
        if event_type == "LOCATION_UNAVAILABLE":
            await _maybe_location_unavailable_alert(db, session=session)
        else:
            await _maybe_geofence_alert(
                db,
                session=session,
                event_type=event_type,
                lat=lat_f,
                lng=lng_f,
            )
        await _auto_resolve_after_event(
            db,
            session=session,
            event_type=event_type,
            lat=lat_f,
            lng=lng_f,
        )
        results.append(
            {
                "client_event_id": client_id,
                "status": "accepted",
                "state": session.state,
                "changed": tr.changed,
            }
        )
        await refresh_live_snapshot(
            db,
            session=session,
            last_event_type=event_type,
            lat=lat_f,
            lng=lng_f,
            accuracy_m=float(ev["accuracy_m"]) if ev.get("accuracy_m") is not None else None,
        )
    await db.commit()
    return results


async def scan_missed_heartbeats(db: AsyncSession) -> int:
    """Open HEARTBEAT_MISSED + publish OFFLINE when no event past stale threshold."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(seconds=HEARTBEAT_STALE_SECONDS)
    rows = (
        await db.scalars(
            select(PresenceSession).where(
                PresenceSession.monitoring_active.is_(True),
                PresenceSession.state != "SESSION_CLOSED",
            )
        )
    ).all()
    opened = 0
    for row in rows:
        last = row.last_event_at or row.state_since
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        if last > cutoff:
            continue
        stale_s = int((now - last).total_seconds())
        before = await db.scalar(
            select(PresenceAlert.id).where(
                PresenceAlert.presence_session_id == row.id,
                PresenceAlert.alert_code == "HEARTBEAT_MISSED",
                PresenceAlert.status == "OPEN",
            )
        )
        if not before:
            await _open_alert_once(
                db,
                session=row,
                alert_code="HEARTBEAT_MISSED",
                severity="WARN",
                message=(
                    f"No location update for {stale_s}s while checked in "
                    "(internet off, app killed, or device silent)."
                ),
                details={
                    "stale_seconds": stale_s,
                    "threshold_seconds": HEARTBEAT_STALE_SECONDS,
                    "last_event_at": last.isoformat(),
                },
            )
            opened += 1
        # Always refresh Valkey so admin SSE sees Net Off promptly.
        last_ev = await db.scalar(
            select(PresenceEvent)
            .where(PresenceEvent.presence_session_id == row.id)
            .order_by(PresenceEvent.occurred_at.desc())
            .limit(1)
        )
        await refresh_live_snapshot(
            db,
            session=row,
            last_event_type=last_ev.event_type if last_ev else None,
            lat=float(last_ev.lat) if last_ev and last_ev.lat is not None else None,
            lng=float(last_ev.lng) if last_ev and last_ev.lng is not None else None,
            force_offline=True,
        )
    if opened:
        await db.commit()
    return opened


async def promote_exits(db: AsyncSession) -> int:
    """Promote POSSIBLE_EXIT → OUTSIDE_SUSPECTED when exit window elapsed."""
    rows = (
        await db.scalars(
            select(PresenceSession).where(
                PresenceSession.state == "POSSIBLE_EXIT",
                PresenceSession.monitoring_active.is_(True),
            )
        )
    ).all()
    promoted = 0
    now = datetime.now(UTC)
    for row in rows:
        office = await db.get(Office, row.office_id)
        minutes = int((office.policy or {}).get("presence_exit_minutes", 15)) if office else 15
        if row.state_since + timedelta(minutes=minutes) > now:
            continue
        tr = promote_possible_exit(row.state)
        if not tr.changed:
            continue
        row.state = tr.new_state
        row.state_since = now
        await _open_alert_once(
            db,
            session=row,
            alert_code="OUTSIDE_SUSPECTED",
            severity="INFO",
            message="Employee may be outside the office geofence.",
            details={"previous_state": "POSSIBLE_EXIT", "exit_minutes": minutes},
        )
        last_ev = await db.scalar(
            select(PresenceEvent)
            .where(PresenceEvent.presence_session_id == row.id)
            .order_by(PresenceEvent.occurred_at.desc())
            .limit(1)
        )
        await refresh_live_snapshot(
            db,
            session=row,
            last_event_type=last_ev.event_type if last_ev else "EXIT",
            lat=float(last_ev.lat) if last_ev and last_ev.lat is not None else None,
            lng=float(last_ev.lng) if last_ev and last_ev.lng is not None else None,
        )
        promoted += 1
    if promoted:
        await db.commit()
    return promoted


async def purge_old_events(db: AsyncSession, *, retention_days: int = 60) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    result = await db.execute(delete(PresenceEvent).where(PresenceEvent.received_at < cutoff))
    await db.commit()
    return int(result.rowcount or 0)


async def review_alert(
    db: AsyncSession,
    *,
    alert: PresenceAlert,
    actor_user_id: UUID,
    status: str,
    note: str | None,
) -> PresenceAlert:
    alert.status = status
    alert.review_note = note
    alert.reviewed_by = actor_user_id
    await write_audit(
        db,
        organization_id=alert.organization_id,
        actor_user_id=actor_user_id,
        action="presence.alert_review",
        entity_type="presence_alert",
        entity_id=str(alert.id),
        after={"status": status, "note": note},
    )
    await db.commit()
    await db.refresh(alert)
    return alert


def geofence_payload(office: Office) -> dict:
    return {
        "enabled": True,
        "office_id": str(office.id),
        "lat": float(office.lat) if office.lat is not None else None,
        "lng": float(office.lng) if office.lng is not None else None,
        "radius_m": office.geofence_radius_m,
        "exit_minutes": int((office.policy or {}).get("presence_exit_minutes", 15)),
    }


def _gps_from_event(last_event_type: str | None, *, had_coords: bool) -> str:
    if last_event_type == "LOCATION_UNAVAILABLE":
        return "OFF"
    if had_coords or last_event_type in {"DWELL", "ENTER", "EXIT"}:
        return "ON"
    return "UNKNOWN"


def compute_presence_status(
    *,
    monitoring_active: bool,
    presence_state: str | None,
    last_event_type: str | None,
    last_event_at: datetime | None,
    distance_m: float | None,
    radius_m: float | None,
    had_coords: bool = False,
    force_offline: bool = False,
) -> dict[str, int | str | None]:
    """Return signal + separate net/gps. Signals: OK|OUTSIDE|GPS_OFF|OFFLINE|UNKNOWN."""
    stale_seconds: int | None = None
    if last_event_at is not None:
        ts = last_event_at if last_event_at.tzinfo else last_event_at.replace(tzinfo=UTC)
        stale_seconds = max(0, int((datetime.now(UTC) - ts).total_seconds()))
    if not monitoring_active or presence_state == "SESSION_CLOSED":
        return {
            "signal": "UNKNOWN",
            "net": None,
            "gps": None,
            "stale_seconds": stale_seconds,
        }
    gps = _gps_from_event(last_event_type, had_coords=had_coords)
    if presence_state == "LOCATION_UNAVAILABLE":
        gps = "OFF"
    offline = force_offline or (
        stale_seconds is not None and stale_seconds > HEARTBEAT_STALE_SECONDS
    )
    if offline:
        return {
            "signal": "OFFLINE",
            "net": "OFF",
            "gps": gps,  # keep last known GPS — do not force Unknown
            "stale_seconds": stale_seconds,
        }
    if last_event_type == "LOCATION_UNAVAILABLE" or presence_state == "LOCATION_UNAVAILABLE":
        return {
            "signal": "GPS_OFF",
            "net": "ON",
            "gps": "OFF",
            "stale_seconds": stale_seconds,
        }
    if presence_state in {"OUTSIDE_SUSPECTED", "POSSIBLE_EXIT"}:
        return {
            "signal": "OUTSIDE",
            "net": "ON",
            "gps": gps if gps != "UNKNOWN" else "ON",
            "stale_seconds": stale_seconds,
        }
    if (
        distance_m is not None
        and radius_m is not None
        and distance_m > radius_m * 1.15
    ):
        return {
            "signal": "OUTSIDE",
            "net": "ON",
            "gps": gps if gps != "UNKNOWN" else "ON",
            "stale_seconds": stale_seconds,
        }
    return {
        "signal": "OK",
        "net": "ON",
        "gps": gps if gps != "UNKNOWN" else "ON",
        "stale_seconds": stale_seconds,
    }


def compute_presence_signal(
    *,
    monitoring_active: bool,
    presence_state: str | None,
    last_event_type: str | None,
    last_event_at: datetime | None,
    distance_m: float | None,
    radius_m: float | None,
) -> tuple[str, int | None]:
    """Compat wrapper → (signal, stale_seconds)."""
    status = compute_presence_status(
        monitoring_active=monitoring_active,
        presence_state=presence_state,
        last_event_type=last_event_type,
        last_event_at=last_event_at,
        distance_m=distance_m,
        radius_m=radius_m,
    )
    return str(status["signal"] or "UNKNOWN"), (
        int(status["stale_seconds"]) if status["stale_seconds"] is not None else None
    )


async def refresh_live_snapshot(
    db: AsyncSession,
    *,
    session: PresenceSession,
    last_event_type: str | None,
    lat: float | None = None,
    lng: float | None = None,
    accuracy_m: float | None = None,
    force_offline: bool = False,
) -> None:
    """Dual-write live Net/GPS snapshot to Valkey (fail-open)."""
    from app.modules.presence import live_store

    office = await db.get(Office, session.office_id)
    distance_m: float | None = None
    radius_m = float(office.geofence_radius_m) if office and office.geofence_radius_m else None
    if (
        lat is not None
        and lng is not None
        and office is not None
        and office.lat is not None
        and office.lng is not None
    ):
        distance_m = round(
            _haversine_m(lat, lng, float(office.lat), float(office.lng)),
            1,
        )
    # Prefer explicit coords; else last coord event for GPS last-known.
    if lat is None or lng is None:
        last_coord = await db.scalar(
            select(PresenceEvent)
            .where(
                PresenceEvent.presence_session_id == session.id,
                PresenceEvent.lat.is_not(None),  # type: ignore[attr-defined]
                PresenceEvent.lng.is_not(None),  # type: ignore[attr-defined]
            )
            .order_by(PresenceEvent.occurred_at.desc())
            .limit(1)
        )
        if last_coord is not None:
            lat = float(last_coord.lat) if last_coord.lat is not None else None
            lng = float(last_coord.lng) if last_coord.lng is not None else None
            if accuracy_m is None and last_coord.accuracy_m is not None:
                accuracy_m = float(last_coord.accuracy_m)
            if (
                distance_m is None
                and lat is not None
                and lng is not None
                and office is not None
                and office.lat is not None
                and office.lng is not None
            ):
                distance_m = round(
                    _haversine_m(lat, lng, float(office.lat), float(office.lng)),
                    1,
                )

    last_at = session.last_event_at
    status = compute_presence_status(
        monitoring_active=bool(session.monitoring_active),
        presence_state=session.state,
        last_event_type=last_event_type,
        last_event_at=last_at,
        distance_m=distance_m,
        radius_m=radius_m,
        had_coords=lat is not None and lng is not None,
        force_offline=force_offline,
    )
    await live_store.upsert_live(
        {
            "presence_session_id": session.id,
            "attendance_session_id": session.attendance_session_id,
            "employee_id": session.employee_id,
            "office_id": session.office_id,
            "organization_id": session.organization_id,
            "state": session.state,
            "monitoring_active": session.monitoring_active,
            "signal": status["signal"],
            "net": status["net"],
            "gps": status["gps"],
            "lat": lat,
            "lng": lng,
            "accuracy_m": accuracy_m,
            "distance_m": distance_m,
            "last_event_at": last_at.isoformat() if last_at else None,
            "last_event_type": last_event_type,
            "stale_seconds": status["stale_seconds"],
        }
    )


async def hydrate_org_live(db: AsyncSession, *, organization_id: UUID) -> int:
    """Rebuild Valkey open-set for an org from active presence sessions."""
    rows = (
        await db.scalars(
            select(PresenceSession).where(
                PresenceSession.organization_id == organization_id,
                PresenceSession.monitoring_active.is_(True),
                PresenceSession.state != "SESSION_CLOSED",
            )
        )
    ).all()
    n = 0
    for row in rows:
        last_ev = await db.scalar(
            select(PresenceEvent)
            .where(PresenceEvent.presence_session_id == row.id)
            .order_by(PresenceEvent.occurred_at.desc())
            .limit(1)
        )
        await refresh_live_snapshot(
            db,
            session=row,
            last_event_type=last_ev.event_type if last_ev else None,
            lat=float(last_ev.lat) if last_ev and last_ev.lat is not None else None,
            lng=float(last_ev.lng) if last_ev and last_ev.lng is not None else None,
            accuracy_m=(
                float(last_ev.accuracy_m)
                if last_ev and last_ev.accuracy_m is not None
                else None
            ),
        )
        n += 1
    return n
