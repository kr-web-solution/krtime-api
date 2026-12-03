from __future__ import annotations

from pydantic import BaseModel, Field


class KioskCreate(BaseModel):
    office_id: str
    name: str = Field(min_length=1, max_length=120)


class KioskCreateOut(BaseModel):
    id: str
    office_id: str
    name: str
    status: str
    provisioning_code: str


class KioskOut(BaseModel):
    id: str
    office_id: str
    organization_id: str
    name: str
    status: str
    ble_capable: bool
    ble_service_uuid: str | None
    last_heartbeat_at: str | None
    battery_pct: float | None
    charging: bool | None
    app_version: str | None
    online_status: str
    secret_version: int


class KioskProvisionIn(BaseModel):
    code: str = Field(min_length=4, max_length=32)
    ble_capable: bool = False
    app_version: str | None = None


class KioskProvisionOut(BaseModel):
    kiosk_id: str
    kiosk_secret: str
    ble_service_uuid: str | None
    name: str
    office_id: str


class HeartbeatIn(BaseModel):
    battery_pct: float | None = None
    charging: bool | None = None
    ble_state: bool | None = None
    app_version: str | None = None
    local_time_ms: int | None = None


class HeartbeatOut(BaseModel):
    server_time_ms: int
    qr_window_seconds: int
    status: str


class OfficeQrOut(BaseModel):
    office_id: str
    office_name: str | None
    kiosk_id: str
    qr_payload: str
    window: int
    serial: int
    window_seconds: int
    seconds_remaining: int
    server_time_ms: int
