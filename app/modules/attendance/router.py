from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from typing import Annotated, Any, AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import AttendanceFlag, AttendanceSession, Employee, Office, PresenceEvent, PresenceSession
from app.modules.attendance import protocol
from app.modules.attendance.schemas import (
    AttendanceCorrectIn,
    ChallengeCompleteIn,
    ChallengeCreateIn,
    FlagOut,
    FlagReviewIn,
    LiveSessionOut,
    ManualCheckoutIn,
    SessionOut,
)
from app.modules.presence import service as presence_service
from app.modules.rbac.service import (
    assert_office_access,
    is_super_admin,
    load_grants,
    office_filter_for_permission,
)


async def _require_attendance_self(
    db: AsyncSession, current: CurrentUser
) -> CurrentUser:
    """Self-service attendance: any grant of attendance.view (including OWN)."""
    if await is_super_admin(db, current.actor):
        return current
    grants = await load_grants(db, current.actor)
    if "attendance.view" not in grants:
        raise HTTPException(status_code=403, detail="Forbidden")
    return current

router = APIRouter(prefix="/api/v1/attendance", tags=["attendance"])


def _session_out(s: AttendanceSession) -> SessionOut:
    return SessionOut(
        id=str(s.id),
        employee_id=str(s.employee_id),
        office_id=str(s.office_id),
        work_date=s.work_date.isoformat(),
        check_in_at=s.check_in_at.isoformat() if s.check_in_at else None,
        check_out_at=s.check_out_at.isoformat() if s.check_out_at else None,
        check_in_assurance=s.check_in_assurance,
        check_out_assurance=s.check_out_assurance,
        status=s.status,
        source=s.source,
        total_minutes=s.total_minutes,
        late_minutes=s.late_minutes,
        flags=list(s.flags or []),
    )


def _evidence_float(evidence: dict[str, Any] | None, key: str) -> float | None:
    if not evidence:
        return None
    raw = evidence.get(key)
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _duration_minutes(s: AttendanceSession) -> int | None:
    if s.check_in_at is None:
        return None
    end = s.check_out_at or datetime.now(UTC)
    start = s.check_in_at if s.check_in_at.tzinfo else s.check_in_at.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    return max(0, int((end - start).total_seconds() // 60))


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    from math import asin, cos, radians, sin, sqrt

    r = 6371000.0
    dlat = radians(lat2 - lat1)
    dlng = radians(lng2 - lng1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2
    return 2 * r * asin(sqrt(a))


async def _live_session_out(db: AsyncSession, s: AttendanceSession) -> LiveSessionOut:
    from app.modules.presence import live_store

    emp = await db.get(Employee, s.employee_id)
    office = await db.get(Office, s.office_id)
    evidence = s.check_in_evidence or {}
    presence = await db.scalar(
        select(PresenceSession)
        .where(PresenceSession.attendance_session_id == s.id)
        .order_by(PresenceSession.created_at.desc())
        .limit(1)
    )
    last_event = None
    last_coord_event = None
    if presence is not None:
        last_event = await db.scalar(
            select(PresenceEvent)
            .where(PresenceEvent.presence_session_id == presence.id)
            .order_by(PresenceEvent.occurred_at.desc())
            .limit(1)
        )
        last_coord_event = await db.scalar(
            select(PresenceEvent)
            .where(
                PresenceEvent.presence_session_id == presence.id,
                PresenceEvent.lat.is_not(None),  # type: ignore[attr-defined]
                PresenceEvent.lng.is_not(None),  # type: ignore[attr-defined]
            )
            .order_by(PresenceEvent.occurred_at.desc())
            .limit(1)
        )
    policy = (office.policy if office else {}) or {}
    late = s.late_minutes
    if s.check_in_at is not None and late is None:
        shift = await protocol._resolve_employee_shift(db, emp) if emp else None
        late = protocol._late_minutes(policy, s.check_in_at, shift=shift)
    base = _session_out(s)
    payload = base.model_dump()
    payload["late_minutes"] = late

    office_lat = float(office.lat) if office and office.lat is not None else None
    office_lng = float(office.lng) if office and office.lng is not None else None
    office_radius = (
        float(office.geofence_radius_m)
        if office and office.geofence_radius_m is not None
        else None
    )

    # Prefer Valkey hot snapshot for live Net/GPS/coords.
    hot = await live_store.get_live_by_attendance(s.organization_id, s.id)

    live_lat = hot.get("lat") if hot else None
    live_lng = hot.get("lng") if hot else None
    if live_lat is None and last_coord_event and last_coord_event.lat is not None:
        live_lat = float(last_coord_event.lat)
    if live_lng is None and last_coord_event and last_coord_event.lng is not None:
        live_lng = float(last_coord_event.lng)

    pin_lat = live_lat if live_lat is not None else _evidence_float(evidence, "lat")
    pin_lng = live_lng if live_lng is not None else _evidence_float(evidence, "lng")

    distance_m = hot.get("distance_m") if hot else None
    if distance_m is None and (
        pin_lat is not None
        and pin_lng is not None
        and office_lat is not None
        and office_lng is not None
    ):
        distance_m = round(_haversine_m(pin_lat, pin_lng, office_lat, office_lng), 1)

    last_at = presence.last_event_at if presence else None
    live_event_type = (
        (hot.get("last_event_type") if hot else None)
        or (last_event.event_type if last_event else None)
    )
    net_status: str | None = None
    gps_status: str | None = None
    if s.status != "OPEN":
        signal, stale_seconds = "UNKNOWN", None
        if last_at is not None:
            ts = last_at if last_at.tzinfo else last_at.replace(tzinfo=UTC)
            stale_seconds = max(0, int((datetime.now(UTC) - ts).total_seconds()))
    elif hot and hot.get("signal"):
        signal = str(hot["signal"])
        stale_seconds = hot.get("stale_seconds")
        if isinstance(stale_seconds, str):
            try:
                stale_seconds = int(stale_seconds)
            except ValueError:
                stale_seconds = None
        # Recompute staleness from clock so OFFLINE flips without waiting for job.
        last_iso = hot.get("last_event_at")
        if last_iso:
            try:
                ts = datetime.fromisoformat(str(last_iso).replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
                stale_seconds = max(0, int((datetime.now(UTC) - ts).total_seconds()))
            except ValueError:
                pass
        status = presence_service.compute_presence_status(
            monitoring_active=bool(
                hot.get("monitoring_active")
                if hot.get("monitoring_active") is not None
                else (presence.monitoring_active if presence else False)
            ),
            presence_state=(hot.get("state") or (presence.state if presence else None)),
            last_event_type=live_event_type,
            last_event_at=(
                datetime.fromisoformat(str(last_iso).replace("Z", "+00:00"))
                if last_iso
                else last_at
            ),
            distance_m=distance_m if isinstance(distance_m, (int, float)) else None,
            radius_m=office_radius,
            had_coords=live_lat is not None and live_lng is not None,
        )
        signal = str(status["signal"] or signal)
        stale_seconds = status["stale_seconds"]  # type: ignore[assignment]
        net_status = status["net"]  # type: ignore[assignment]
        gps_status = status["gps"]  # type: ignore[assignment]
    else:
        status = presence_service.compute_presence_status(
            monitoring_active=bool(presence.monitoring_active) if presence else False,
            presence_state=presence.state if presence else None,
            last_event_type=last_event.event_type if last_event else None,
            last_event_at=last_at,
            distance_m=distance_m if isinstance(distance_m, (int, float)) else None,
            radius_m=office_radius,
            had_coords=live_lat is not None and live_lng is not None,
        )
        signal = str(status["signal"] or "UNKNOWN")
        stale_seconds = status["stale_seconds"]  # type: ignore[assignment]
        net_status = status["net"]  # type: ignore[assignment]
        gps_status = status["gps"]  # type: ignore[assignment]

    return LiveSessionOut(
        **payload,
        employee_name=emp.full_name if emp else None,
        employee_code=emp.employee_code if emp else None,
        employee_email=emp.email if emp else None,
        office_name=office.name if office else None,
        office_code=office.code if office else None,
        office_lat=office_lat,
        office_lng=office_lng,
        office_radius_m=office_radius,
        duration_minutes=_duration_minutes(s),
        check_in_lat=_evidence_float(evidence, "lat"),
        check_in_lng=_evidence_float(evidence, "lng"),
        check_in_accuracy_m=_evidence_float(evidence, "accuracy"),
        check_in_gps_status=str(evidence.get("gps_status")) if evidence.get("gps_status") else None,
        presence_session_id=str(presence.id) if presence else None,
        presence_state=(hot.get("state") if hot and hot.get("state") else None)
        or (presence.state if presence else None),
        presence_monitoring_active=(
            bool(hot["monitoring_active"])
            if hot and hot.get("monitoring_active") is not None
            else (presence.monitoring_active if presence else None)
        ),
        presence_last_event_at=(
            (hot.get("last_event_at") if hot else None)
            or (
                presence.last_event_at.isoformat()
                if presence and presence.last_event_at
                else None
            )
        ),
        live_lat=live_lat,
        live_lng=live_lng,
        live_event_type=live_event_type,
        presence_signal=signal,
        distance_m=float(distance_m) if distance_m is not None else None,
        presence_stale_seconds=stale_seconds if isinstance(stale_seconds, int) else None,
        net_status=net_status,
        gps_status=gps_status,
    )


async def _employee_for_user(db: AsyncSession, user_id: UUID) -> Employee:
    emp = await db.scalar(select(Employee).where(Employee.user_id == user_id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile linked")
    return emp


@router.post("/challenges")
async def create_challenge(
    payload: ChallengeCreateIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    await _require_attendance_self(db, current)
    emp = await _employee_for_user(db, current.user.id)
    ip = request.client.host if request.client else None
    return await protocol.create_challenge(
        db,
        employee=emp,
        user_id=current.user.id,
        qr_payload=payload.qr_payload,
        purpose=payload.purpose,
        idempotency_key=idempotency_key,
        ip=ip,
    )


create_challenge.__permission__ = "attendance.view"  # type: ignore[attr-defined]


@router.post("/challenges/{challenge_id}/complete")
async def complete_challenge(
    challenge_id: UUID,
    payload: ChallengeCompleteIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    await _require_attendance_self(db, current)
    emp = await _employee_for_user(db, current.user.id)
    ip = request.client.host if request.client else None
    return await protocol.complete_challenge(
        db,
        employee=emp,
        user_id=current.user.id,
        challenge_id=challenge_id,
        client_ts_ms=payload.client_ts_ms,
        lat=payload.lat,
        lng=payload.lng,
        accuracy=payload.accuracy,
        is_mock=payload.is_mock,
        kiosk_nonce=payload.kiosk_nonce,
        ble_proof_b64=payload.ble_proof_b64,
        rssi=payload.rssi,
        app_version=payload.app_version,
        signature_b64=payload.signature,
        idempotency_key=idempotency_key,
        ip=ip,
        face_image_b64=payload.face_image_b64,
        liveness_proof=payload.liveness_proof,
    )


complete_challenge.__permission__ = "attendance.view"  # type: ignore[attr-defined]


@router.get("/sessions/today", response_model=SessionOut | None)
async def today_session(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> SessionOut | None:
    await _require_attendance_self(db, current)
    emp = await _employee_for_user(db, current.user.id)
    row = await db.scalar(
        select(AttendanceSession)
        .where(
            AttendanceSession.employee_id == emp.id,
            AttendanceSession.work_date == date.today(),
        )
        .order_by(AttendanceSession.created_at.desc())
        .limit(1)
    )
    return _session_out(row) if row else None


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
    employee_id: str | None = None,
    work_date: str | None = None,
    limit: int = 50,
) -> list[SessionOut]:
    q = (
        select(AttendanceSession)
        .where(AttendanceSession.organization_id == current.actor.organization_id)
        .order_by(AttendanceSession.work_date.desc())
        .limit(min(limit, 100))
    )
    grants = await load_grants(db, current.actor)
    held = grants.get("attendance.view")
    allowed = await office_filter_for_permission(db, current.actor, "attendance.view")
    if held == "OWN":
        if current.actor.employee_id is None:
            return []
        q = q.where(AttendanceSession.employee_id == current.actor.employee_id)
    elif employee_id:
        q = q.where(AttendanceSession.employee_id == UUID(employee_id))
        if allowed is not None:
            # Scope check applied after fetch via office filter on sessions
            pass
    if held != "OWN" and allowed is not None:
        if not allowed:
            return []
        q = q.where(AttendanceSession.office_id.in_(allowed))
    if work_date:
        q = q.where(AttendanceSession.work_date == date.fromisoformat(work_date))
    rows = (await db.scalars(q)).all()
    return [_session_out(s) for s in rows]


@router.get("/sessions/{session_id}", response_model=SessionOut)
async def get_session(
    session_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
) -> SessionOut:
    row = await db.get(AttendanceSession, session_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    grants = await load_grants(db, current.actor)
    if grants.get("attendance.view") == "OWN":
        if row.employee_id != current.actor.employee_id:
            raise HTTPException(status_code=404, detail="Not found")
    else:
        await assert_office_access(db, current.actor, "attendance.view", row.office_id)
    return _session_out(row)


@router.get("/live", response_model=list[LiveSessionOut])
async def live_attendance(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
    office_id: str | None = None,
) -> list[LiveSessionOut]:
    q = select(AttendanceSession).where(
        AttendanceSession.organization_id == current.actor.organization_id,
        AttendanceSession.status == "OPEN",
        AttendanceSession.work_date == date.today(),
    )
    allowed = await office_filter_for_permission(db, current.actor, "attendance.view")
    if office_id:
        oid = UUID(office_id)
        await assert_office_access(db, current.actor, "attendance.view", oid)
        q = q.where(AttendanceSession.office_id == oid)
    elif allowed is not None:
        if not allowed:
            return []
        q = q.where(AttendanceSession.office_id.in_(allowed))
    rows = (await db.scalars(q.order_by(AttendanceSession.check_in_at.desc()))).all()
    return [await _live_session_out(db, s) for s in rows]


@router.get("/today", response_model=list[LiveSessionOut])
async def today_attendance(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
    office_id: str | None = None,
) -> list[LiveSessionOut]:
    """All of today’s sessions (open + closed) with full detail for admin desk."""
    q = select(AttendanceSession).where(
        AttendanceSession.organization_id == current.actor.organization_id,
        AttendanceSession.work_date == date.today(),
    )
    allowed = await office_filter_for_permission(db, current.actor, "attendance.view")
    if office_id:
        oid = UUID(office_id)
        await assert_office_access(db, current.actor, "attendance.view", oid)
        q = q.where(AttendanceSession.office_id == oid)
    elif allowed is not None:
        if not allowed:
            return []
        q = q.where(AttendanceSession.office_id.in_(allowed))
    rows = (
        await db.scalars(
            q.order_by(
                AttendanceSession.status.asc(),
                AttendanceSession.check_in_at.desc(),
            )
        )
    ).all()
    return [await _live_session_out(db, s) for s in rows]


@router.get("/stream")
async def attendance_stream(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.view"))],
    office_id: str | None = None,
) -> StreamingResponse:
    """SSE live presence patches (Valkey pub/sub) for the admin desk."""
    from app.modules.presence import live_store

    org_id = current.actor.organization_id
    allowed = await office_filter_for_permission(db, current.actor, "attendance.view")
    office_filter: UUID | None = None
    if office_id:
        office_filter = UUID(office_id)
        await assert_office_access(db, current.actor, "attendance.view", office_filter)

    if await live_store.open_set_empty(org_id):
        await presence_service.hydrate_org_live(db, organization_id=org_id)

    snapshot = await live_store.list_live(org_id, office_id=office_filter)
    if allowed is not None:
        allowed_set = {str(x) for x in allowed}
        snapshot = [r for r in snapshot if r.get("office_id") in allowed_set]

    async def event_gen() -> AsyncIterator[str]:
        yield f"event: snapshot\ndata: {json.dumps(snapshot, separators=(',', ':'))}\n\n"
        client = live_store.pubsub_client()
        pubsub = client.pubsub()
        try:
            await pubsub.subscribe(live_store.channel(org_id))
            last_ping = asyncio.get_event_loop().time()
            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                now = asyncio.get_event_loop().time()
                if msg and msg.get("type") == "message":
                    raw = msg.get("data")
                    try:
                        patch = json.loads(raw) if isinstance(raw, str) else raw
                    except (TypeError, json.JSONDecodeError):
                        patch = None
                    if isinstance(patch, dict):
                        oid = patch.get("office_id")
                        if office_filter and oid and oid != str(office_filter):
                            pass
                        elif allowed is not None and oid and oid not in {str(x) for x in allowed}:
                            pass
                        else:
                            yield (
                                f"event: presence\ndata: "
                                f"{json.dumps(patch, separators=(',', ':'))}\n\n"
                            )
                if now - last_ping >= 15:
                    yield ": ping\n\n"
                    last_ping = now
                await asyncio.sleep(0.05)
        finally:
            try:
                await pubsub.unsubscribe(live_store.channel(org_id))
                await pubsub.aclose()
            except Exception:  # noqa: BLE001
                pass
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001
                pass

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/manual-checkout", response_model=SessionOut)
async def manual_checkout(
    session_id: UUID,
    payload: ManualCheckoutIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.manual_checkout"))],
) -> SessionOut:
    row = await db.get(AttendanceSession, session_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    await assert_office_access(db, current.actor, "attendance.manual_checkout", row.office_id)
    row = await protocol.manual_checkout(
        db, session=row, actor_user_id=current.user.id, reason=payload.reason
    )
    return _session_out(row)


@router.post("/sessions/{session_id}/delete", status_code=204, response_class=Response)
async def delete_session(
    session_id: UUID,
    payload: ManualCheckoutIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> Response:
    """Hard-delete a check-in/out record. Super Admin only (testing / correction wipe)."""
    if not await is_super_admin(db, current.actor):
        raise HTTPException(status_code=403, detail="Super Admin only")
    row = await db.get(AttendanceSession, session_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    note = (payload.reason or "").strip() or "Super Admin test wipe"
    await protocol.delete_session(
        db, session=row, actor_user_id=current.user.id, reason=note
    )
    return Response(status_code=204)


@router.post("/correct", response_model=SessionOut, status_code=201)
async def correct_attendance(
    payload: AttendanceCorrectIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.correct"))],
) -> SessionOut:
    emp = await db.get(Employee, UUID(payload.employee_id))
    office = await db.get(Office, UUID(payload.office_id))
    if (
        emp is None
        or office is None
        or emp.organization_id != current.actor.organization_id
        or office.organization_id != current.actor.organization_id
        or emp.deleted_at is not None
    ):
        raise HTTPException(status_code=404, detail="Employee or office not found")
    await assert_office_access(db, current.actor, "attendance.correct", office.id)

    def _parse_dt(raw: str | None) -> datetime | None:
        if not raw:
            return None
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return value

    work_date = date.fromisoformat(payload.work_date)
    row = await protocol.correct_attendance(
        db,
        organization_id=current.actor.organization_id,
        employee=emp,
        office_id=office.id,
        actor_user_id=current.user.id,
        work_date=work_date,
        check_in_at=_parse_dt(payload.check_in_at),
        check_out_at=_parse_dt(payload.check_out_at),
        reason=payload.reason.strip(),
    )
    return _session_out(row)


@router.get("/flags", response_model=list[FlagOut])
async def list_flags(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.review_flags"))],
    review_status: str = "OPEN",
) -> list[FlagOut]:
    q = (
        select(AttendanceFlag)
        .join(AttendanceSession, AttendanceSession.id == AttendanceFlag.session_id)
        .where(
            AttendanceSession.organization_id == current.actor.organization_id,
            AttendanceFlag.review_status == review_status,
        )
        .order_by(AttendanceFlag.created_at.desc())
        .limit(100)
    )
    allowed = await office_filter_for_permission(db, current.actor, "attendance.review_flags")
    if allowed is not None:
        if not allowed:
            return []
        q = q.where(AttendanceSession.office_id.in_(allowed))
    rows = (await db.scalars(q)).all()
    return [
        FlagOut(
            id=str(f.id),
            session_id=str(f.session_id),
            flag_code=f.flag_code,
            severity=f.severity,
            review_status=f.review_status,
            details=f.details,
        )
        for f in rows
    ]


@router.post("/flags/{flag_id}/review", response_model=FlagOut)
async def review_flag(
    flag_id: UUID,
    payload: FlagReviewIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("attendance.review_flags"))],
) -> FlagOut:
    flag = await db.get(AttendanceFlag, flag_id)
    if flag is None:
        raise HTTPException(status_code=404, detail="Not found")
    session = await db.get(AttendanceSession, flag.session_id)
    if session is None or session.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    flag.review_status = payload.review_status
    flag.review_note = payload.review_note
    flag.reviewed_by = current.user.id
    await db.commit()
    await db.refresh(flag)
    return FlagOut(
        id=str(flag.id),
        session_id=str(flag.session_id),
        flag_code=flag.flag_code,
        severity=flag.severity,
        review_status=flag.review_status,
        details=flag.details,
    )

