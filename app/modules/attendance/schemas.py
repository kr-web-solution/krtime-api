from __future__ import annotations

from pydantic import BaseModel, Field


class ChallengeCreateIn(BaseModel):
    qr_payload: str = Field(min_length=8)
    purpose: str = Field(pattern="^(CHECKIN|CHECKOUT)$")


class ChallengeCompleteIn(BaseModel):
    client_ts_ms: int
    lat: float
    lng: float
    accuracy: float
    is_mock: bool = False
    kiosk_nonce: str = ""
    ble_proof_b64: str = ""
    rssi: int = -100
    app_version: str = "0.0.0"
    signature: str
    face_image_b64: str | None = Field(default=None, max_length=5_000_000)
    liveness_proof: dict | None = None


class FaceVerifyChallengeIn(BaseModel):
    image_b64: str = Field(min_length=32, max_length=5_000_000)


class ManualCheckoutIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class AttendanceCorrectIn(BaseModel):
    employee_id: str
    office_id: str
    work_date: str
    check_in_at: str | None = None
    check_out_at: str | None = None
    reason: str = Field(min_length=3, max_length=500)


class SessionOut(BaseModel):
    id: str
    employee_id: str
    office_id: str
    work_date: str
    check_in_at: str | None
    check_out_at: str | None
    check_in_assurance: str | None
    check_out_assurance: str | None
    status: str
    source: str
    total_minutes: int | None
    late_minutes: int | None
    flags: list


class LiveSessionOut(SessionOut):
    """Open/today session with employee, office, GPS, and presence enrichments."""

    employee_name: str | None = None
    employee_code: str | None = None
    employee_email: str | None = None
    office_name: str | None = None
    office_code: str | None = None
    office_lat: float | None = None
    office_lng: float | None = None
    office_radius_m: float | None = None
    duration_minutes: int | None = None
    check_in_lat: float | None = None
    check_in_lng: float | None = None
    check_in_accuracy_m: float | None = None
    check_in_gps_status: str | None = None
    presence_session_id: str | None = None
    presence_state: str | None = None
    presence_monitoring_active: bool | None = None
    presence_last_event_at: str | None = None
    live_lat: float | None = None
    live_lng: float | None = None
    live_event_type: str | None = None
    # Admin map signal: OK | OUTSIDE | GPS_OFF | OFFLINE | UNKNOWN
    presence_signal: str | None = None
    distance_m: float | None = None
    presence_stale_seconds: int | None = None
    # Split live status (Valkey-backed); ON | OFF | UNKNOWN
    net_status: str | None = None
    gps_status: str | None = None


class FlagOut(BaseModel):
    id: str
    session_id: str
    flag_code: str
    severity: str
    review_status: str
    details: dict | None


class FlagReviewIn(BaseModel):
    review_status: str = Field(pattern="^(REVIEWED|DISMISSED)$")
    review_note: str | None = None
