from __future__ import annotations

from pydantic import BaseModel, Field


class PresenceEventIn(BaseModel):
    client_event_id: str = Field(min_length=8, max_length=64)
    presence_session_id: str
    event_type: str = Field(pattern="^(ENTER|EXIT|DWELL|LOCATION_UNAVAILABLE)$")
    lat: float | None = None
    lng: float | None = None
    accuracy_m: float | None = None
    occurred_at: str | None = None


class PresenceEventsBatchIn(BaseModel):
    events: list[PresenceEventIn] = Field(min_length=1, max_length=50)


class PresenceSessionOut(BaseModel):
    id: str
    attendance_session_id: str
    employee_id: str
    office_id: str
    state: str
    state_since: str
    last_event_at: str | None
    monitoring_active: bool
    employee_name: str | None = None
    employee_email: str | None = None
    last_lat: float | None = None
    last_lng: float | None = None
    last_event_type: str | None = None
    # Same signal model as live attendance map
    presence_signal: str | None = None
    distance_m: float | None = None
    presence_stale_seconds: int | None = None
    net_status: str | None = None
    gps_status: str | None = None
    office_lat: float | None = None
    office_lng: float | None = None
    office_radius_m: float | None = None
    office_name: str | None = None


class PresenceEventOut(BaseModel):
    id: str
    presence_session_id: str
    client_event_id: str
    event_type: str
    lat: float | None
    lng: float | None
    accuracy_m: float | None
    occurred_at: str
    received_at: str


class PresenceAlertOut(BaseModel):
    id: str
    presence_session_id: str
    employee_id: str
    office_id: str
    alert_code: str
    severity: str
    message: str
    disclaimer: str
    status: str
    details: dict | None
    employee_name: str | None = None
    employee_email: str | None = None


class AlertReviewIn(BaseModel):
    status: str = Field(pattern="^(REVIEWED|DISMISSED)$")
    review_note: str | None = None
