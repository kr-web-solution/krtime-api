"""Mobile home + onboarding + face enrollment — /api/v1/me/*."""

from __future__ import annotations

import base64
import binascii
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user
from app.models import AttendanceSession, DeviceChangeRequest, Employee, EmployeeDevice, Office, PresenceSession
from app.models.payslip import Payslip
from app.modules.employees.face_match import (
    FACE_MODEL_VERSION,
    FaceQualityError,
    embed_face,
    encrypt_embedding,
    verify_probe_against_employee,
)
from app.modules.presence.service import geofence_payload

router = APIRouter(prefix="/api/v1/me", tags=["me"])


class FaceVerifyIn(BaseModel):
    image_b64: str = Field(min_length=32, max_length=5_000_000)
    liveness_proof: dict[str, Any] | None = None


def _employee(db_emp: Employee | None) -> Employee:
    if db_emp is None:
        raise HTTPException(status_code=400, detail="No employee profile linked")
    return db_emp


@router.get("/home")
async def me_home(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    today = None
    presence = None
    if emp:
        # Prefer any OPEN session (may be overnight from a prior work_date) so the
        # app shows checked-in and routes to Check out instead of a dead Check-in loop.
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
    if emp:
        from sqlalchemy import func

        payslip_count = int(
            await db.scalar(
                select(func.count()).select_from(Payslip).where(Payslip.employee_id == emp.id)
            )
            or 0
        )
    settings = get_settings()
    return {
        "today_session": today,
        "presence": presence,
        "payslip_count": payslip_count,
        "min_app_version": settings.min_app_version,
        "server_time": datetime.now(UTC).isoformat(),
        "employee_id": str(emp.id) if emp else None,
    }


me_home.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/onboarding")
async def me_onboarding(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    from app.models import ConsentNotice, ConsentRecord

    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    face_enrolled = bool(emp and (emp.face_embedding_enc or emp.photo_path))
    require_face = True
    if emp and emp.primary_office_id:
        office = await db.get(Office, emp.primary_office_id)
        if office is not None:
            require_face = bool((office.policy or {}).get("require_face", True))
    trusted = None
    if emp:
        trusted = await db.scalar(
            select(EmployeeDevice).where(
                EmployeeDevice.employee_id == emp.id,
                EmployeeDevice.status == "ACTIVE",
            )
        )
    pending = await db.scalar(
        select(DeviceChangeRequest).where(
            DeviceChangeRequest.user_id == current.user.id,
            DeviceChangeRequest.channel == "APP",
            DeviceChangeRequest.status == "PENDING",
        )
    )
    if trusted:
        device_status = "TRUSTED"
    elif pending:
        device_status = "PENDING"
    elif emp is None:
        device_status = "NO_EMPLOYEE"
    else:
        device_status = "UNBOUND"

    pending_consents: list[dict[str, Any]] = []
    notices = (
        await db.scalars(
            select(ConsentNotice).where(
                ConsentNotice.organization_id == current.actor.organization_id,
                ConsentNotice.is_current.is_(True),
            )
        )
    ).all()
    for notice in notices:
        accepted = False
        if emp is not None:
            accepted = (
                await db.scalar(
                    select(ConsentRecord.id).where(
                        ConsentRecord.employee_id == emp.id,
                        ConsentRecord.consent_type == notice.consent_type,
                        ConsentRecord.version == notice.version,
                    )
                )
            ) is not None
        if not accepted:
            pending_consents.append(
                {
                    "consent_type": notice.consent_type,
                    "version": notice.version,
                    "title": notice.title,
                    "body": notice.body,
                }
            )

    return {
        "face_enrolled": face_enrolled,
        "require_face": require_face,
        "must_change_password": current.user.must_change_password,
        "device_status": device_status,
        "pending_request_id": str(pending.id) if pending else None,
        "employee_id": str(emp.id) if emp else None,
        "full_name": (emp.full_name if emp else current.user.full_name),
        "pending_consents": pending_consents,
    }


me_onboarding.__permission__ = "authenticated"  # type: ignore[attr-defined]


def _require_liveness(proof: dict[str, Any] | None) -> dict[str, Any]:
    if not proof or not isinstance(proof, dict):
        raise HTTPException(status_code=400, detail="LIVENESS_REQUIRED")
    # Blink-only liveness (smile optional / legacy)
    if not proof.get("blink"):
        raise HTTPException(status_code=400, detail="LIVENESS_FAILED")
    return {
        "blink": bool(proof.get("blink")),
        "smile": bool(proof.get("smile")),
        "challenge_ms": proof.get("challenge_ms"),
        "frame_count": proof.get("frame_count"),
        "app_version": proof.get("app_version"),
    }


@router.post("/face")
async def enroll_face(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    file: UploadFile = File(...),
    liveness_blink: str = Form("true"),
    liveness_smile: str = Form("false"),
) -> dict[str, Any]:
    emp = _employee(await db.scalar(select(Employee).where(Employee.user_id == current.user.id)))
    # Blink-only; smile form field ignored for gating
    if liveness_blink.lower() not in {"1", "true", "yes"}:
        raise HTTPException(status_code=400, detail="LIVENESS_FAILED")
    _ = liveness_smile
    raw = await file.read()
    if len(raw) < 1_000 or len(raw) > 8_000_000:
        raise HTTPException(status_code=400, detail="Invalid image size")
    content = (file.content_type or "").lower()
    if content and content not in {"image/jpeg", "image/jpg", "image/png", "application/octet-stream"}:
        raise HTTPException(status_code=400, detail="Upload a JPEG or PNG selfie")

    try:
        embedding = embed_face(raw)
    except FaceQualityError as exc:
        raise HTTPException(status_code=400, detail=exc.code) from exc

    settings = get_settings()
    root = Path(settings.storage_path) / "faces" / str(emp.organization_id)
    root.mkdir(parents=True, exist_ok=True)
    dest = root / f"{emp.id}_{uuid.uuid4().hex}.jpg"
    dest.write_bytes(raw)
    emp.photo_path = str(dest)
    emp.face_embedding_enc = encrypt_embedding(embedding)
    emp.face_model_version = FACE_MODEL_VERSION
    emp.face_enrolled_at = datetime.now(UTC)
    await db.commit()
    return {
        "face_enrolled": True,
        "face_model_version": FACE_MODEL_VERSION,
        "message": "Face enrolled",
    }


enroll_face.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/face/verify")
async def verify_face(
    payload: FaceVerifyIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Standalone face check against enrolled embedding."""
    emp = _employee(await db.scalar(select(Employee).where(Employee.user_id == current.user.id)))
    if not emp.face_embedding_enc and not emp.photo_path:
        raise HTTPException(status_code=400, detail="Face not enrolled")
    _require_liveness(payload.liveness_proof)
    try:
        probe = base64.b64decode(payload.image_b64.split(",")[-1], validate=False)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 image") from exc
    try:
        matched, score, model = verify_probe_against_employee(
            probe_bytes=probe,
            embedding_enc=emp.face_embedding_enc,
            photo_path=emp.photo_path,
            model_version=emp.face_model_version,
        )
    except FaceQualityError as exc:
        raise HTTPException(status_code=400, detail=exc.code) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Lazily persist embedding when only photo existed
    if matched and not emp.face_embedding_enc and emp.photo_path:
        try:
            emp.face_embedding_enc = encrypt_embedding(embed_face(probe))
            emp.face_model_version = FACE_MODEL_VERSION
            emp.face_enrolled_at = emp.face_enrolled_at or datetime.now(UTC)
            await db.commit()
        except Exception:  # noqa: BLE001
            pass
    return {
        "matched": matched,
        "score": score,
        "face_model_version": model,
        "message": "Face matched" if matched else "Face did not match — try again",
    }


verify_face.__permission__ = "authenticated"  # type: ignore[attr-defined]
