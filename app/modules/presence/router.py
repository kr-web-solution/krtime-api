from __future__ import annotations

from datetime import UTC
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import Employee, Office, PresenceAlert, PresenceEvent, PresenceSession
from app.modules.presence import service as presence_service
from app.modules.presence.schemas import (
    AlertReviewIn,
    PresenceAlertOut,
    PresenceEventOut,
    PresenceEventsBatchIn,
    PresenceSessionOut,
)
from app.modules.rbac.service import assert_office_access, office_filter_for_permission

router = APIRouter(prefix="/api/v1/presence", tags=["presence"])


def _event_out(e: PresenceEvent) -> PresenceEventOut:
    return PresenceEventOut(
        id=str(e.id),
        presence_session_id=str(e.presence_session_id),
        client_event_id=e.client_event_id,
        event_type=e.event_type,
        lat=e.lat,
        lng=e.lng,
        accuracy_m=e.accuracy_m,
        occurred_at=e.occurred_at.isoformat(),
        received_at=e.received_at.isoformat(),
    )


def _alert_out(
    a: PresenceAlert,
    *,
    employee_name: str | None = None,
    employee_email: str | None = None,
) -> PresenceAlertOut:
    return PresenceAlertOut(
        id=str(a.id),
        presence_session_id=str(a.presence_session_id),
        employee_id=str(a.employee_id),
        office_id=str(a.office_id),
        alert_code=a.alert_code,
        severity=a.severity,
        message=a.message,
        disclaimer=a.disclaimer,
        status=a.status,
        details=a.details,
        employee_name=employee_name,
        employee_email=employee_email,
    )


async def _enrich_session(db: AsyncSession, s: PresenceSession) -> PresenceSessionOut:
    emp = await db.get(Employee, s.employee_id)
    office = await db.get(Office, s.office_id)
    last = await db.scalar(
        select(PresenceEvent)
        .where(PresenceEvent.presence_session_id == s.id)
        .order_by(PresenceEvent.occurred_at.desc())
        .limit(1)
    )
    last_coord = await db.scalar(
        select(PresenceEvent)
        .where(
            PresenceEvent.presence_session_id == s.id,
            PresenceEvent.lat.is_not(None),  # type: ignore[attr-defined]
            PresenceEvent.lng.is_not(None),  # type: ignore[attr-defined]
        )
        .order_by(PresenceEvent.occurred_at.desc())
        .limit(1)
    )
    office_lat = float(office.lat) if office and office.lat is not None else None
    office_lng = float(office.lng) if office and office.lng is not None else None
    office_radius = (
        float(office.geofence_radius_m)
        if office and office.geofence_radius_m is not None
        else None
    )
    pin_lat = float(last_coord.lat) if last_coord and last_coord.lat is not None else None
    pin_lng = float(last_coord.lng) if last_coord and last_coord.lng is not None else None
    distance_m = None
    if (
        pin_lat is not None
        and pin_lng is not None
        and office_lat is not None
        and office_lng is not None
    ):
        distance_m = round(
            presence_service._haversine_m(pin_lat, pin_lng, office_lat, office_lng),
            1,
        )
    last_at = s.last_event_at
    if last_at is not None and last_at.tzinfo is None:
        last_at = last_at.replace(tzinfo=UTC)
    status = presence_service.compute_presence_status(
        monitoring_active=bool(s.monitoring_active),
        presence_state=s.state,
        last_event_type=last.event_type if last else None,
        last_event_at=last_at,
        distance_m=distance_m,
        radius_m=office_radius,
        had_coords=pin_lat is not None and pin_lng is not None,
    )
    return PresenceSessionOut(
        id=str(s.id),
        attendance_session_id=str(s.attendance_session_id),
        employee_id=str(s.employee_id),
        office_id=str(s.office_id),
        state=s.state,
        state_since=s.state_since.isoformat(),
        last_event_at=s.last_event_at.isoformat() if s.last_event_at else None,
        monitoring_active=s.monitoring_active,
        employee_name=emp.full_name if emp else None,
        employee_email=emp.email if emp else None,
        last_lat=pin_lat,
        last_lng=pin_lng,
        last_event_type=last.event_type if last else None,
        presence_signal=str(status["signal"] or "UNKNOWN"),
        distance_m=distance_m,
        presence_stale_seconds=(
            int(status["stale_seconds"]) if status["stale_seconds"] is not None else None
        ),
        net_status=str(status["net"]) if status["net"] else None,
        gps_status=str(status["gps"]) if status["gps"] else None,
        office_lat=office_lat,
        office_lng=office_lng,
        office_radius_m=office_radius,
        office_name=office.name if office else None,
    )


async def _enrich_alert(db: AsyncSession, a: PresenceAlert) -> PresenceAlertOut:
    emp = await db.get(Employee, a.employee_id)
    return _alert_out(
        a,
        employee_name=emp.full_name if emp else None,
        employee_email=emp.email if emp else None,
    )


async def _employee(db: AsyncSession, user_id: UUID) -> Employee:
    emp = await db.scalar(select(Employee).where(Employee.user_id == user_id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile linked")
    return emp


@router.post("/events")
async def post_events(
    payload: PresenceEventsBatchIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    emp = await _employee(db, current.user.id)
    results = await presence_service.ingest_events(
        db,
        employee_id=emp.id,
        organization_id=current.actor.organization_id,
        events=[e.model_dump() for e in payload.events],
    )
    return {"results": results}


post_events.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/mine", response_model=PresenceSessionOut | None)
async def my_presence(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> PresenceSessionOut | None:
    emp = await _employee(db, current.user.id)
    row = await db.scalar(
        select(PresenceSession)
        .where(
            PresenceSession.employee_id == emp.id,
            PresenceSession.monitoring_active.is_(True),
        )
        .order_by(PresenceSession.created_at.desc())
        .limit(1)
    )
    return await _enrich_session(db, row) if row else None


my_presence.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/mine/events", response_model=list[PresenceEventOut])
async def my_presence_events(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    limit: int = 50,
) -> list[PresenceEventOut]:
    """Employee transparency: own presence events."""
    emp = await _employee(db, current.user.id)
    sessions = (
        await db.scalars(
            select(PresenceSession.id)
            .where(PresenceSession.employee_id == emp.id)
            .order_by(PresenceSession.created_at.desc())
            .limit(5)
        )
    ).all()
    if not sessions:
        return []
    rows = (
        await db.scalars(
            select(PresenceEvent)
            .where(PresenceEvent.presence_session_id.in_(list(sessions)))
            .order_by(PresenceEvent.occurred_at.desc())
            .limit(min(limit, 100))
        )
    ).all()
    return [_event_out(e) for e in rows]


my_presence_events.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/sessions/{session_id}", response_model=PresenceSessionOut)
async def get_presence_session(
    session_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("presence.view"))],
) -> PresenceSessionOut:
    row = await db.get(PresenceSession, session_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await assert_office_access(db, current.actor, "presence.view", row.office_id)
    return await _enrich_session(db, row)


@router.get("/sessions/{session_id}/events", response_model=list[PresenceEventOut])
async def presence_session_events(
    session_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("presence.view"))],
    limit: int = 200,
    hours: int = 48,
) -> list[PresenceEventOut]:
    """Manager trail: GPS points for a presence session (short retention window)."""
    from datetime import UTC, datetime, timedelta

    row = await db.get(PresenceSession, session_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await assert_office_access(db, current.actor, "presence.view", row.office_id)
    since = datetime.now(UTC) - timedelta(hours=max(1, min(hours, 72)))
    rows = (
        await db.scalars(
            select(PresenceEvent)
            .where(
                PresenceEvent.presence_session_id == row.id,
                PresenceEvent.occurred_at >= since,
            )
            .order_by(PresenceEvent.occurred_at.asc())
            .limit(min(max(limit, 1), 500))
        )
    ).all()
    return [_event_out(e) for e in rows]


presence_session_events.__permission__ = "presence.view"  # type: ignore[attr-defined]


@router.get("/live", response_model=list[PresenceSessionOut])
async def live_presence(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("presence.view"))],
    office_id: str | None = None,
) -> list[PresenceSessionOut]:
    q = select(PresenceSession).where(
        PresenceSession.organization_id == current.actor.organization_id,
        PresenceSession.monitoring_active.is_(True),
    )
    allowed = await office_filter_for_permission(db, current.actor, "presence.view")
    if office_id:
        oid = UUID(office_id)
        await assert_office_access(db, current.actor, "presence.view", oid)
        q = q.where(PresenceSession.office_id == oid)
    elif allowed is not None:
        if not allowed:
            return []
        q = q.where(PresenceSession.office_id.in_(allowed))
    rows = (await db.scalars(q.order_by(PresenceSession.last_event_at.desc().nullslast()))).all()
    return [await _enrich_session(db, s) for s in rows]


@router.get("/alerts", response_model=list[PresenceAlertOut])
async def list_alerts(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("presence.view"))],
    status: str = "OPEN",
    office_id: str | None = None,
) -> list[PresenceAlertOut]:
    q = select(PresenceAlert).where(
        PresenceAlert.organization_id == current.actor.organization_id,
        PresenceAlert.status == status,
    )
    allowed = await office_filter_for_permission(db, current.actor, "presence.view")
    if office_id:
        oid = UUID(office_id)
        await assert_office_access(db, current.actor, "presence.view", oid)
        q = q.where(PresenceAlert.office_id == oid)
    elif allowed is not None:
        if not allowed:
            return []
        q = q.where(PresenceAlert.office_id.in_(allowed))
    rows = (
        await db.scalars(q.order_by(PresenceAlert.created_at.desc()).limit(100))
    ).all()
    return [await _enrich_alert(db, a) for a in rows]


@router.post("/alerts/{alert_id}/review", response_model=PresenceAlertOut)
async def review_alert(
    alert_id: UUID,
    payload: AlertReviewIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("presence.view"))],
) -> PresenceAlertOut:
    alert = await db.get(PresenceAlert, alert_id)
    if alert is None or alert.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await assert_office_access(db, current.actor, "presence.view", alert.office_id)
    alert = await presence_service.review_alert(
        db,
        alert=alert,
        actor_user_id=current.user.id,
        status=payload.status,
        note=payload.review_note,
    )
    return await _enrich_alert(db, alert)
