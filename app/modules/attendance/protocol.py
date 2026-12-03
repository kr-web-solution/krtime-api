"""Attendance challenge/complete protocol (Part 8)."""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto_attendance import (
    ble_proof,
    build_canon,
    compute_assurance,
    decrypt_secret,
    haversine_m,
    meets_min_assurance,
    parse_qr_payload,
    verify_ecdsa_p256_signature,
    verify_qr_code,
)
from app.models import (
    AttendanceAttempt,
    AttendanceChallenge,
    AttendanceFlag,
    AttendanceSession,
    ConsentNotice,
    ConsentRecord,
    Employee,
    EmployeeDevice,
    EmployeeOfficeAssignment,
    IdempotencyKey,
    Office,
    OfficeKiosk,
    Shift,
)
from app.modules.audit.service import write_audit

# Windows needs the `tzdata` package for IANA zones; fall back to fixed IST.
try:
    DEFAULT_TZ: ZoneInfo | timezone = ZoneInfo("Asia/Kolkata")
except Exception:  # noqa: BLE001
    DEFAULT_TZ = timezone(timedelta(hours=5, minutes=30))


class RejectError(Exception):
    def __init__(self, code: str, detail: str | None = None) -> None:
        self.code = code
        self.detail = detail or code
        super().__init__(self.code)


async def _log_attempt(
    db: AsyncSession,
    *,
    employee_id: UUID | None,
    kiosk_id: UUID | None,
    result: str,
    reject_reason: str | None,
    evidence: dict | None,
    ip: str | None,
) -> None:
    db.add(
        AttendanceAttempt(
            employee_id=employee_id,
            kiosk_id=kiosk_id,
            result=result,
            reject_reason=reject_reason,
            evidence=evidence,
            ip=ip,
            created_at=datetime.now(UTC),
        )
    )


async def get_idempotent(
    db: AsyncSession, *, key: str, user_id: UUID, route: str, body_hash: str
) -> dict[str, Any] | None:
    row = await db.get(IdempotencyKey, key)
    if row is None:
        return None
    if row.user_id != user_id or row.route != route:
        raise HTTPException(status_code=422, detail="Idempotency key reuse mismatch")
    if row.request_hash != body_hash:
        raise HTTPException(status_code=422, detail="Idempotency key body mismatch")
    return row.response


async def save_idempotent(
    db: AsyncSession,
    *,
    key: str,
    user_id: UUID,
    route: str,
    body_hash: str,
    response: dict[str, Any],
) -> None:
    db.add(
        IdempotencyKey(
            key=key,
            user_id=user_id,
            route=route,
            request_hash=body_hash,
            response=response,
            created_at=datetime.now(UTC),
        )
    )


def body_hash(payload: dict[str, Any]) -> str:
    import json

    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()


async def _active_device(db: AsyncSession, employee_id: UUID) -> EmployeeDevice:
    # Prefer most recently seen ACTIVE device when multiples exist.
    device = await db.scalar(
        select(EmployeeDevice)
        .where(
            EmployeeDevice.employee_id == employee_id,
            EmployeeDevice.status == "ACTIVE",
        )
        .order_by(
            EmployeeDevice.last_seen_at.desc().nullslast(),
            EmployeeDevice.registered_at.desc(),
        )
        .limit(1)
    )
    if device is None:
        raise RejectError("DEVICE_NOT_APPROVED")
    return device


async def _assigned_to_office(db: AsyncSession, employee_id: UUID, office_id: UUID) -> bool:
    today = date.today()
    row = await db.scalar(
        select(EmployeeOfficeAssignment).where(
            EmployeeOfficeAssignment.employee_id == employee_id,
            EmployeeOfficeAssignment.office_id == office_id,
            EmployeeOfficeAssignment.effective_from <= today,
            (EmployeeOfficeAssignment.effective_to.is_(None))
            | (EmployeeOfficeAssignment.effective_to >= today),
        )
    )
    if row:
        return True
    emp = await db.get(Employee, employee_id)
    return emp is not None and emp.primary_office_id == office_id


async def create_challenge(
    db: AsyncSession,
    *,
    employee: Employee,
    user_id: UUID,
    qr_payload: str,
    purpose: str,
    idempotency_key: str | None,
    ip: str | None,
) -> dict[str, Any]:
    payload = {"qr_payload": qr_payload, "purpose": purpose}
    bh = body_hash(payload)
    if idempotency_key:
        cached = await get_idempotent(
            db, key=idempotency_key, user_id=user_id, route="challenges", body_hash=bh
        )
        if cached:
            return cached

    try:
        if purpose not in {"CHECKIN", "CHECKOUT"}:
            raise RejectError("QR_INVALID", "Invalid purpose")

        settings = get_settings()
        # Require acceptance of the current privacy notice (not any historical record).
        privacy_notice = await db.scalar(
            select(ConsentNotice).where(
                ConsentNotice.organization_id == employee.organization_id,
                ConsentNotice.consent_type == "privacy",
                ConsentNotice.is_current.is_(True),
            )
        )
        if privacy_notice is not None:
            consent = await db.scalar(
                select(ConsentRecord).where(
                    ConsentRecord.employee_id == employee.id,
                    ConsentRecord.consent_type == "privacy",
                    ConsentRecord.version == privacy_notice.version,
                )
            )
            if consent is None:
                raise RejectError("CONSENT_REQUIRED")
        else:
            # No published privacy notice → still require at least one consent record.
            consent = await db.scalar(
                select(ConsentRecord).where(ConsentRecord.employee_id == employee.id).limit(1)
            )
            if consent is None:
                raise RejectError("CONSENT_REQUIRED")

        device = await _active_device(db, employee.id)
        try:
            kiosk_id, window, code, serial = parse_qr_payload(qr_payload)
        except ValueError:
            raise RejectError("QR_INVALID") from None

        kiosk = await db.get(OfficeKiosk, kiosk_id)
        if kiosk is None or kiosk.status != "ACTIVE" or kiosk.revoked_at or not kiosk.secret_enc:
            raise RejectError("KIOSK_OFFLINE_OR_REVOKED")
        if kiosk.organization_id != employee.organization_id:
            raise RejectError("QR_INVALID")

        office = await db.get(Office, kiosk.office_id)
        if office is None:
            raise RejectError("QR_INVALID")
        policy = office.policy or {}
        w = max(10, min(15, int(policy.get("qr_window_seconds", 10))))
        secret = decrypt_secret(kiosk.secret_enc)
        now_s = int(datetime.now(UTC).timestamp())
        # Reject stale serials (QR already rotated after another scan)
        from app.modules.kiosks.service import _qr_serial, bump_qr_serial

        current_serial = await _qr_serial(kiosk.id)
        if serial != current_serial:
            raise RejectError("QR_EXPIRED", "QR already used — scan the new code")
        if not verify_qr_code(
            secret,
            kiosk.id,
            window,
            code,
            now_seconds=now_s,
            window_seconds=w,
            serial=serial,
        ):
            current = now_s // w
            if window not in {current, current - 1, current + 1}:
                raise RejectError("QR_EXPIRED")
            raise RejectError("QR_INVALID")

        if not await _assigned_to_office(db, employee.id, office.id):
            raise RejectError("NOT_ASSIGNED_TO_OFFICE")

        open_session = await db.scalar(
            select(AttendanceSession).where(
                AttendanceSession.employee_id == employee.id,
                AttendanceSession.status == "OPEN",
            )
        )
        today_local = datetime.now(DEFAULT_TZ).date()
        if purpose == "CHECKIN" and open_session is not None:
            # Overnight / prior-day open session: auto-close so a new day check-in can proceed.
            if open_session.work_date < today_local:
                await _auto_close_stale_open_session(db, session=open_session)
                open_session = None
            else:
                raise RejectError(
                    "ALREADY_CHECKED_IN",
                    "You’re already checked in — use Check out",
                )
        if purpose == "CHECKOUT" and open_session is None:
            raise RejectError("NOT_CHECKED_IN")

        # unique per employee/kiosk/window/purpose
        existing = await db.scalar(
            select(AttendanceChallenge).where(
                AttendanceChallenge.employee_id == employee.id,
                AttendanceChallenge.kiosk_id == kiosk.id,
                AttendanceChallenge.qr_window == window,
                AttendanceChallenge.purpose == purpose,
            )
        )
        if existing is not None:
            raise RejectError("CHALLENGE_USED_OR_EXPIRED", "Window already used")

        nonce = secrets.token_hex(16)
        challenge = AttendanceChallenge(
            employee_id=employee.id,
            device_id=device.id,
            kiosk_id=kiosk.id,
            office_id=office.id,
            purpose=purpose,
            server_nonce=nonce,
            qr_window=window,
            expires_at=datetime.now(UTC) + timedelta(seconds=60),
            status="ISSUED",
            created_at=datetime.now(UTC),
        )
        db.add(challenge)
        await db.flush()
        # Force kiosk display to mint a new QR right away (next employee can't reuse)
        await bump_qr_serial(kiosk.id)

        require_ble = bool(policy.get("require_ble", False)) and kiosk.ble_capable
        # Default True in production; set office.policy.require_face=false for QR+GPS testing.
        require_face = bool(policy.get("require_face", True))
        resp = {
            "challenge_id": str(challenge.id),
            "server_nonce": nonce,
            "expires_in": 60,
            "purpose": purpose,
            "require_face": require_face,
            "ble": {
                "service_uuid": kiosk.ble_service_uuid,
                "kiosk_ble_name": kiosk.name,
                "require_ble": require_ble,
            },
            "gps_policy": {
                "radius_m": office.geofence_radius_m,
                "max_accuracy_m": office.max_gps_accuracy_m,
                "office_lat": float(office.lat) if office.lat is not None else None,
                "office_lng": float(office.lng) if office.lng is not None else None,
            },
            "min_app_version": settings.min_app_version,
        }
        if idempotency_key:
            await save_idempotent(
                db,
                key=idempotency_key,
                user_id=user_id,
                route="challenges",
                body_hash=bh,
                response=resp,
            )
        await db.commit()
        return resp
    except RejectError as e:
        await _log_attempt(
            db,
            employee_id=employee.id,
            kiosk_id=None,
            result="REJECT",
            reject_reason=e.code,
            evidence={"qr_payload": qr_payload[:80]},
            ip=ip,
        )
        await db.commit()
        raise HTTPException(status_code=400, detail={"code": e.code, "detail": e.detail}) from e


def _eval_gps(
    *,
    office: Office,
    lat: float,
    lng: float,
    accuracy: float,
    is_mock: bool,
) -> str:
    if is_mock:
        return "GPS_FAIL"
    if office.lat is None or office.lng is None:
        return "GPS_WEAK"
    dist = haversine_m(float(office.lat), float(office.lng), lat, lng)
    radius = office.geofence_radius_m
    max_acc = office.max_gps_accuracy_m
    if dist <= radius and accuracy <= max_acc:
        return "GPS_PASS"
    if dist <= radius + accuracy or (dist <= radius and accuracy > max_acc):
        return "GPS_WEAK"
    return "GPS_FAIL"


async def complete_challenge(
    db: AsyncSession,
    *,
    employee: Employee,
    user_id: UUID,
    challenge_id: UUID,
    client_ts_ms: int,
    lat: float,
    lng: float,
    accuracy: float,
    is_mock: bool,
    kiosk_nonce: str,
    ble_proof_b64: str,
    rssi: int,
    app_version: str,
    signature_b64: str,
    idempotency_key: str | None,
    ip: str | None,
    face_image_b64: str | None = None,
    liveness_proof: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "challenge_id": str(challenge_id),
        "client_ts_ms": client_ts_ms,
        "lat": lat,
        "lng": lng,
        "accuracy": accuracy,
        "signature": signature_b64,
    }
    bh = body_hash(payload)
    if idempotency_key:
        cached = await get_idempotent(
            db, key=idempotency_key, user_id=user_id, route="complete", body_hash=bh
        )
        if cached:
            return cached

    try:
        challenge = await db.scalar(
            select(AttendanceChallenge)
            .where(AttendanceChallenge.id == challenge_id)
            .with_for_update()
        )
        if challenge is None or challenge.employee_id != employee.id:
            raise RejectError("CHALLENGE_USED_OR_EXPIRED")
        if challenge.status != "ISSUED" or challenge.expires_at < datetime.now(UTC):
            raise RejectError("CHALLENGE_USED_OR_EXPIRED")

        device = await db.get(EmployeeDevice, challenge.device_id)
        if device is None or device.status != "ACTIVE":
            raise RejectError("DEVICE_NOT_APPROVED")

        kiosk = await db.get(OfficeKiosk, challenge.kiosk_id)
        office = await db.get(Office, challenge.office_id)
        if kiosk is None or office is None or not kiosk.secret_enc:
            raise RejectError("KIOSK_OFFLINE_OR_REVOKED")

        policy_early = office.policy or {}
        require_face = bool(policy_early.get("require_face", True))

        # Production face gate: liveness + SFace embedding match on CHECKIN/CHECKOUT.
        # Skip when office.policy.require_face is false (QR+GPS automated testing).
        face_meta: dict[str, Any] | None = None
        enrolled = bool(employee.face_embedding_enc or employee.photo_path)
        if require_face and challenge.purpose in {"CHECKIN", "CHECKOUT"}:
            if not enrolled:
                raise RejectError("FACE_NOT_ENROLLED")
            if not face_image_b64:
                raise RejectError("FACE_REQUIRED")
            if not liveness_proof or not isinstance(liveness_proof, dict):
                raise RejectError("LIVENESS_REQUIRED")
            # Blink liveness with minimum challenge duration / frames (client ML Kit).
            if not liveness_proof.get("blink"):
                raise RejectError("LIVENESS_FAILED")
            try:
                challenge_ms = int(liveness_proof.get("challenge_ms") or 0)
            except (TypeError, ValueError):
                challenge_ms = 0
            try:
                frame_count = int(liveness_proof.get("frame_count") or 0)
            except (TypeError, ValueError):
                frame_count = 0
            if challenge_ms < 400 or frame_count < 3:
                raise RejectError("LIVENESS_FAILED", "Liveness challenge too short")
            import base64

            from app.modules.employees.face_match import (
                FACE_MODEL_VERSION,
                FaceQualityError,
                embed_face,
                encrypt_embedding,
                verify_probe_against_employee,
            )

            try:
                probe = base64.b64decode(face_image_b64.split(",")[-1], validate=False)
            except Exception as exc:  # noqa: BLE001
                raise RejectError("FACE_INVALID") from exc
            try:
                matched, score, model = verify_probe_against_employee(
                    probe_bytes=probe,
                    embedding_enc=employee.face_embedding_enc,
                    photo_path=employee.photo_path,
                    model_version=employee.face_model_version,
                )
            except FaceQualityError as exc:
                raise RejectError(exc.code) from exc
            except ValueError as exc:
                raise RejectError(str(exc)) from exc
            face_meta = {
                "matched": matched,
                "score": score,
                "model_version": model,
                "liveness": {
                    "blink": bool(liveness_proof.get("blink")),
                    "smile": bool(liveness_proof.get("smile")),
                    "challenge_ms": liveness_proof.get("challenge_ms"),
                    "frame_count": liveness_proof.get("frame_count"),
                },
            }
            if not matched:
                raise RejectError("FACE_MISMATCH")
            # Backfill embedding from photo-only enrolls
            if not employee.face_embedding_enc:
                try:
                    employee.face_embedding_enc = encrypt_embedding(embed_face(probe))
                    employee.face_model_version = FACE_MODEL_VERSION
                    employee.face_enrolled_at = employee.face_enrolled_at or datetime.now(UTC)
                except Exception:  # noqa: BLE001
                    pass
        elif not require_face:
            face_meta = {"skipped": True, "reason": "require_face=false"}

        now = datetime.now(UTC)
        skew = abs(int(now.timestamp() * 1000) - client_ts_ms)
        if skew > 120_000:
            raise RejectError("TIME_SKEW")

        canon = build_canon(
            challenge_id=challenge.id,
            server_nonce=challenge.server_nonce,
            purpose=challenge.purpose,
            client_ts_ms=client_ts_ms,
            lat=lat,
            lng=lng,
            accuracy=accuracy,
            kiosk_nonce=kiosk_nonce or "",
            ble_proof_b64=ble_proof_b64 or "",
            rssi=rssi,
            app_version=app_version,
        )
        sig_ok = verify_ecdsa_p256_signature(device.public_key, canon, signature_b64)
        if not sig_ok:
            raise RejectError("SIGNATURE_INVALID")

        policy = office.policy or {}
        require_ble = bool(policy.get("require_ble", False)) and kiosk.ble_capable
        ble_ok: bool | None = None
        if ble_proof_b64 and kiosk_nonce:
            secret = decrypt_secret(kiosk.secret_enc)
            expected = ble_proof(
                secret,
                challenge_id=challenge.id,
                server_nonce=challenge.server_nonce,
                device_id=device.id,
                kiosk_nonce=kiosk_nonce,
            )
            try:
                got = base64.b64decode(ble_proof_b64)
            except Exception as e:  # noqa: BLE001
                raise RejectError("BLE_REQUIRED_NOT_FOUND") from e
            ble_ok = hmac_compare(expected, got)
        elif require_ble:
            raise RejectError("BLE_REQUIRED_NOT_FOUND")

        gps_status = _eval_gps(
            office=office, lat=lat, lng=lng, accuracy=accuracy, is_mock=is_mock
        )
        if is_mock:
            gps_status = "GPS_FAIL"

        assurance = compute_assurance(
            signature_ok=True,
            ble_ok=ble_ok,
            gps_status=gps_status,
            ble_required=require_ble,
            kiosk_ble_capable=kiosk.ble_capable,
        )
        if assurance == "REJECT":
            if gps_status == "GPS_FAIL":
                raise RejectError(
                    "MOCK_LOCATION_DETECTED" if is_mock else "GPS_OUTSIDE_OFFICE"
                )
            raise RejectError("ASSURANCE_BELOW_POLICY")

        min_key = (
            "min_assurance_checkin"
            if challenge.purpose == "CHECKIN"
            else "min_assurance_checkout"
        )
        min_default = "MEDIUM" if challenge.purpose == "CHECKIN" else "LOW"
        min_level = str(policy.get(min_key, min_default))
        if not meets_min_assurance(assurance, min_level):
            raise RejectError("ASSURANCE_BELOW_POLICY")

        evidence = {
            "gps_status": gps_status,
            "ble_ok": ble_ok,
            "lat": lat,
            "lng": lng,
            "accuracy": accuracy,
            "is_mock": is_mock,
            "rssi": rssi,
            "app_version": app_version,
            "assurance": assurance,
            "face": face_meta,
        }

        shift = await _resolve_employee_shift(db, employee)
        office_tz = _resolve_tz(office)

        if challenge.purpose == "CHECKIN":
            late_minutes = _apply_check_in_shift_rules(
                shift=shift, policy=policy, now=now, tz=office_tz
            )
            session = AttendanceSession(
                employee_id=employee.id,
                office_id=office.id,
                organization_id=employee.organization_id,
                kiosk_id=kiosk.id,
                work_date=_to_local(now, office_tz).date(),
                check_in_at=now,
                check_in_assurance=assurance,
                check_in_evidence=evidence,
                status="OPEN",
                source="KIOSK",
                late_minutes=late_minutes,
                flags=(
                    (["MOCK_LOCATION"] if is_mock else [])
                    + (["LATE"] if late_minutes > 0 else [])
                ),
            )
            db.add(session)
            await db.flush()
            if is_mock or not device.key_attested:
                db.add(
                    AttendanceFlag(
                        session_id=session.id,
                        flag_code="MOCK_LOCATION" if is_mock else "KEY_NOT_HARDWARE_BACKED",
                        severity="WARNING",
                        details=evidence,
                    )
                )
            challenge.status = "REDEEMED"
            challenge.redeemed_at = now
            from app.modules.presence import service as presence_service

            presence = await presence_service.maybe_start_presence(
                db, attendance_session=session
            )
            monitoring: dict[str, Any] | None = None
            if presence is not None:
                monitoring = {
                    "presence_session_id": str(presence.id),
                    "geofence": presence_service.geofence_payload(office),
                }
            resp = {
                "session_id": str(session.id),
                "check_in_at": now.isoformat(),
                "office": {"id": str(office.id), "name": office.name},
                "assurance": assurance,
                "late_minutes": session.late_minutes or 0,
                "monitoring": monitoring,
            }
        else:
            session = await db.scalar(
                select(AttendanceSession)
                .where(
                    AttendanceSession.employee_id == employee.id,
                    AttendanceSession.status == "OPEN",
                )
                .with_for_update()
            )
            if session is None:
                raise RejectError("NOT_CHECKED_IN")
            early_leave = _apply_check_out_shift_rules(
                shift=shift, policy=policy, now=now, tz=office_tz
            )
            session.check_out_at = now
            session.check_out_assurance = assurance
            session.check_out_evidence = evidence
            session.early_leave_minutes = early_leave
            session.status = "CLOSED"
            if session.check_in_at:
                session.total_minutes = int(
                    (now - session.check_in_at).total_seconds() // 60
                )
            if early_leave > 0:
                flags = list(session.flags or [])
                if "EARLY_LEAVE" not in flags:
                    flags.append("EARLY_LEAVE")
                session.flags = flags
            from app.modules.presence import service as presence_service

            await presence_service.close_presence_for_attendance(
                db, attendance_session_id=session.id
            )
            challenge.status = "REDEEMED"
            challenge.redeemed_at = now
            resp = {
                "session_id": str(session.id),
                "check_out_at": now.isoformat(),
                "office": {"id": str(office.id), "name": office.name},
                "assurance": assurance,
                "total_minutes": session.total_minutes,
                "early_leave_minutes": early_leave,
                "monitoring": {"enabled": False, "state": "SESSION_CLOSED"},
            }

        await write_audit(
            db,
            organization_id=employee.organization_id,
            actor_user_id=user_id,
            action=f"attendance.{challenge.purpose.lower()}",
            entity_type="attendance_session",
            entity_id=resp["session_id"],
            after=resp,
        )
        await _log_attempt(
            db,
            employee_id=employee.id,
            kiosk_id=kiosk.id,
            result="SUCCESS",
            reject_reason=None,
            evidence=evidence,
            ip=ip,
        )
        if idempotency_key:
            await save_idempotent(
                db,
                key=idempotency_key,
                user_id=user_id,
                route="complete",
                body_hash=bh,
                response=resp,
            )
        # WhatsApp / COC-style punch alert
        try:
            from app.modules.notifications import service as notif_service

            await notif_service.notify_attendance(
                db,
                user_id=user_id,
                organization_id=employee.organization_id,
                purpose=challenge.purpose,
                office_name=office.name,
                late_minutes=int(resp.get("late_minutes") or 0),
            )
        except Exception:  # noqa: BLE001 — never fail punch for notify
            pass
        await db.commit()
        return resp
    except RejectError as e:
        await _log_attempt(
            db,
            employee_id=employee.id,
            kiosk_id=None,
            result="REJECT",
            reject_reason=e.code,
            evidence=payload,
            ip=ip,
        )
        await db.commit()
        raise HTTPException(status_code=400, detail={"code": e.code, "detail": e.detail}) from e


def hmac_compare(a: bytes, b: bytes) -> bool:
    import hmac as hm

    return hm.compare_digest(a, b)


def _resolve_tz(office: Office | None) -> ZoneInfo | timezone:
    name = (office.timezone if office is not None else None) or "Asia/Kolkata"
    try:
        return ZoneInfo(name)
    except Exception:
        return DEFAULT_TZ


def _to_local(now: datetime, tz: ZoneInfo | timezone = DEFAULT_TZ) -> datetime:
    aware = now if now.tzinfo else now.replace(tzinfo=UTC)
    return aware.astimezone(tz)


def _combine_local(d: date, t: time, tz: ZoneInfo | timezone = DEFAULT_TZ) -> datetime:
    return datetime(d.year, d.month, d.day, t.hour, t.minute, t.second or 0, tzinfo=tz)


def _shift_window(
    shift: Shift | None,
    local_now: datetime,
    policy: dict,
    tz: ZoneInfo | timezone = DEFAULT_TZ,
) -> tuple[datetime, datetime, int]:
    """Return (start, end, grace_minutes) in office timezone for the active shift day."""
    grace = int(
        (shift.grace_minutes if shift is not None else None)
        or policy.get("late_grace_minutes", 10)
        or 10
    )
    grace = max(0, grace)
    if shift is None:
        start = local_now.replace(hour=9, minute=0, second=0, microsecond=0)
        end = local_now.replace(hour=18, minute=0, second=0, microsecond=0)
        return start, end, grace

    start = _combine_local(local_now.date(), shift.start_time, tz)
    end = _combine_local(local_now.date(), shift.end_time, tz)
    overnight = bool(shift.is_overnight) or end <= start
    if overnight:
        if local_now >= start:
            end = end + timedelta(days=1)
        else:
            start = start - timedelta(days=1)
    return start, end, grace


async def _resolve_employee_shift(
    db: AsyncSession, employee: Employee
) -> Shift | None:
    if employee.default_shift_id:
        row = await db.get(Shift, employee.default_shift_id)
        if row is not None and row.is_active:
            return row
    assign = await db.scalar(
        select(EmployeeOfficeAssignment).where(
            EmployeeOfficeAssignment.employee_id == employee.id,
            EmployeeOfficeAssignment.kind == "PRIMARY",
            EmployeeOfficeAssignment.effective_to.is_(None),
            EmployeeOfficeAssignment.shift_id.is_not(None),
        )
    )
    if assign is not None and assign.shift_id:
        row = await db.get(Shift, assign.shift_id)
        if row is not None and row.is_active:
            return row
    return None


def _late_minutes(
    policy: dict,
    now: datetime,
    shift: Shift | None = None,
    tz: ZoneInfo | timezone = DEFAULT_TZ,
) -> int:
    """Late minutes vs shift start (or 09:00 default). Does not enforce window."""
    local_now = _to_local(now, tz)
    start, _end, grace = _shift_window(shift, local_now, policy, tz)
    late_after = start + timedelta(minutes=grace)
    if local_now <= late_after:
        return 0
    return int((local_now - start).total_seconds() // 60)


def _apply_check_in_shift_rules(
    *,
    shift: Shift | None,
    policy: dict,
    now: datetime,
    tz: ZoneInfo | timezone = DEFAULT_TZ,
) -> int:
    """Enforce earliest check-in (start − grace). Return late_minutes (start + grace)."""
    local_now = _to_local(now, tz)
    start, _end, grace = _shift_window(shift, local_now, policy, tz)
    earliest = start - timedelta(minutes=grace)
    if local_now < earliest:
        raise RejectError(
            "SHIFT_TOO_EARLY",
            f"Check-in opens at {earliest.strftime('%H:%M')} (shift start − {grace}m)",
        )
    return _late_minutes(policy, now, shift=shift, tz=tz)


def _apply_check_out_shift_rules(
    *,
    shift: Shift | None,
    policy: dict,
    now: datetime,
    tz: ZoneInfo | timezone = DEFAULT_TZ,
) -> int:
    """Return early_leave_minutes when leaving before end − grace."""
    local_now = _to_local(now, tz)
    _start, end, grace = _shift_window(shift, local_now, policy, tz)
    earliest_ok = end - timedelta(minutes=grace)
    if local_now >= earliest_ok:
        return 0
    return int((end - local_now).total_seconds() // 60)


async def correct_attendance(
    db: AsyncSession,
    *,
    organization_id: UUID,
    employee: Employee,
    office_id: UUID,
    actor_user_id: UUID,
    work_date: date,
    check_in_at: datetime | None,
    check_out_at: datetime | None,
    reason: str,
) -> AttendanceSession:
    """Office Manager mark/correct attendance (LOW assurance, MANUAL/CORRECTED)."""
    if check_in_at is None and check_out_at is None:
        raise HTTPException(status_code=400, detail="Provide check_in_at and/or check_out_at")
    if check_in_at and check_out_at and check_out_at < check_in_at:
        raise HTTPException(status_code=400, detail="check_out_at must be after check_in_at")

    session = await db.scalar(
        select(AttendanceSession).where(
            AttendanceSession.employee_id == employee.id,
            AttendanceSession.work_date == work_date,
            AttendanceSession.office_id == office_id,
        )
        .order_by(AttendanceSession.created_at.desc())
        .limit(1)
    )
    created = False
    if session is None:
        created = True
        session = AttendanceSession(
            employee_id=employee.id,
            office_id=office_id,
            organization_id=organization_id,
            work_date=work_date,
            status="OPEN",
            source="MANUAL",
            flags=["MANUAL_MARK"],
        )
        db.add(session)
        await db.flush()
    else:
        flags = list(session.flags or [])
        if "CORRECTED" not in flags:
            flags.append("CORRECTED")
        session.flags = flags
        session.source = "CORRECTED"

    if check_in_at is not None:
        session.check_in_at = check_in_at
        session.check_in_assurance = "LOW"
        session.check_in_evidence = {"reason": reason, "manual": True, "actor": str(actor_user_id)}
    if check_out_at is not None:
        session.check_out_at = check_out_at
        session.check_out_assurance = "LOW"
        session.check_out_evidence = {"reason": reason, "manual": True, "actor": str(actor_user_id)}
        session.status = "CLOSED"
    elif session.check_in_at and not session.check_out_at:
        session.status = "OPEN"
    if session.check_in_at and session.check_out_at:
        session.total_minutes = int(
            (session.check_out_at - session.check_in_at).total_seconds() // 60
        )
        session.status = "CLOSED"

    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="attendance.correct",
        entity_type="attendance_session",
        entity_id=str(session.id),
        after={
            "reason": reason,
            "created": created,
            "check_in_at": check_in_at.isoformat() if check_in_at else None,
            "check_out_at": check_out_at.isoformat() if check_out_at else None,
        },
    )
    await db.commit()
    await db.refresh(session)
    return session


async def _auto_close_stale_open_session(
    db: AsyncSession,
    *,
    session: AttendanceSession,
) -> AttendanceSession:
    """Close a prior-day OPEN session so the next day's CHECKIN can start."""
    if session.status != "OPEN":
        return session
    now = datetime.now(UTC)
    # End of that work day in org TZ (23:59:59), not "now", for fair duration.
    day_end_local = datetime.combine(session.work_date, time(23, 59, 59), tzinfo=DEFAULT_TZ)
    checkout_at = day_end_local.astimezone(UTC)
    if session.check_in_at and checkout_at < session.check_in_at:
        checkout_at = now
    session.check_out_at = checkout_at
    session.check_out_assurance = "LOW"
    session.source = "SYSTEM"
    session.status = "CLOSED"
    session.check_out_evidence = {
        "reason": "Auto-closed: open past work date when starting new check-in",
        "auto_stale": True,
    }
    if session.check_in_at:
        session.total_minutes = int((checkout_at - session.check_in_at).total_seconds() // 60)
    flags = list(session.flags or [])
    if "MISSING_CHECKOUT" not in flags:
        flags.append("MISSING_CHECKOUT")
    if "AUTO_CLOSED_STALE" not in flags:
        flags.append("AUTO_CLOSED_STALE")
    session.flags = flags
    from app.modules.presence import service as presence_service

    await presence_service.close_presence_for_attendance(
        db, attendance_session_id=session.id
    )
    await write_audit(
        db,
        organization_id=session.organization_id,
        actor_user_id=None,
        action="attendance.auto_close_stale",
        entity_type="attendance_session",
        entity_id=str(session.id),
        after={"work_date": session.work_date.isoformat(), "check_out_at": checkout_at.isoformat()},
    )
    await db.flush()
    return session


async def manual_checkout(
    db: AsyncSession,
    *,
    session: AttendanceSession,
    actor_user_id: UUID,
    reason: str,
) -> AttendanceSession:
    if session.status != "OPEN":
        raise HTTPException(status_code=400, detail="Session not open")
    now = datetime.now(UTC)
    session.check_out_at = now
    session.check_out_assurance = "LOW"
    session.source = "MANUAL"
    session.status = "CLOSED"
    session.check_out_evidence = {"reason": reason, "manual": True}
    if session.check_in_at:
        session.total_minutes = int((now - session.check_in_at).total_seconds() // 60)
    flags = list(session.flags or [])
    flags.append("MANUAL_CHECKOUT")
    session.flags = flags
    from app.modules.presence import service as presence_service

    await presence_service.close_presence_for_attendance(
        db, attendance_session_id=session.id
    )
    await write_audit(
        db,
        organization_id=session.organization_id,
        actor_user_id=actor_user_id,
        action="attendance.manual_checkout",
        entity_type="attendance_session",
        entity_id=str(session.id),
        after={"reason": reason},
    )
    await db.commit()
    await db.refresh(session)
    return session


async def delete_session(
    db: AsyncSession,
    *,
    session: AttendanceSession,
    actor_user_id: UUID,
    reason: str,
) -> None:
    """Hard-delete a check-in/out session (Super Admin testing / correction wipe)."""
    snapshot = {
        "employee_id": str(session.employee_id),
        "office_id": str(session.office_id),
        "work_date": session.work_date.isoformat(),
        "status": session.status,
        "check_in_at": session.check_in_at.isoformat() if session.check_in_at else None,
        "check_out_at": session.check_out_at.isoformat() if session.check_out_at else None,
        "source": session.source,
        "reason": reason,
    }
    from sqlalchemy import delete as sql_delete

    from app.models import PresenceAlert, PresenceEvent, PresenceSession

    presence = await db.scalar(
        select(PresenceSession).where(PresenceSession.attendance_session_id == session.id)
    )
    if presence is not None:
        from app.modules.presence import live_store

        await live_store.remove_live(
            organization_id=session.organization_id,
            presence_session_id=presence.id,
            attendance_session_id=session.id,
        )
        await db.execute(sql_delete(PresenceEvent).where(PresenceEvent.presence_session_id == presence.id))
        await db.execute(sql_delete(PresenceAlert).where(PresenceAlert.presence_session_id == presence.id))
        await db.execute(sql_delete(PresenceSession).where(PresenceSession.id == presence.id))
    else:
        from app.modules.presence import live_store

        await live_store.remove_live(
            organization_id=session.organization_id,
            attendance_session_id=session.id,
        )
    await db.execute(sql_delete(AttendanceFlag).where(AttendanceFlag.session_id == session.id))
    await write_audit(
        db,
        organization_id=session.organization_id,
        actor_user_id=actor_user_id,
        action="attendance.delete_session",
        entity_type="attendance_session",
        entity_id=str(session.id),
        before=snapshot,
        after={"deleted": True, "reason": reason},
    )
    await db.delete(session)
    await db.commit()
