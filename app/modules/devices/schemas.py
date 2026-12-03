from __future__ import annotations

from pydantic import BaseModel, Field


class EnrollmentCodeCreate(BaseModel):
    employee_id: str


class EnrollmentCodeOut(BaseModel):
    employee_id: str
    code: str
    expires_in_seconds: int = 900


class DeviceEnrollIn(BaseModel):
    code: str = Field(min_length=4, max_length=32)
    public_key: str = Field(min_length=32)
    device_model: str | None = None
    os_version: str | None = None
    app_version: str | None = None
    key_attested: bool = False
    security_level: str | None = None


class DeviceOut(BaseModel):
    id: str
    employee_id: str
    status: str
    key_attested: bool
    security_level: str | None
    device_model: str | None
    os_version: str | None
    app_version: str | None
    registered_at: str
    revoked_at: str | None = None
