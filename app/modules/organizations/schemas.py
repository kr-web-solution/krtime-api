from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class OrganizationOut(BaseModel):
    id: str
    name: str
    code: str
    timezone: str
    currency: str
    status: str
    settings: dict[str, Any]


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    timezone: str | None = None
    currency: str | None = None
    settings: dict[str, Any] | None = None


class MapsUrlIn(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


class MapsUrlOut(BaseModel):
    lat: float
    lng: float
    place_name: str | None = None
    resolved_url: str | None = None


class OfficeIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    code: str = Field(min_length=1, max_length=40)
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    geofence_radius_m: int = Field(default=100, ge=10, le=5000)
    max_gps_accuracy_m: int = Field(default=50, ge=5, le=200)
    timezone: str = "Asia/Kolkata"
    weekly_off: list[Any] = Field(default_factory=list)
    policy: dict[str, Any] = Field(default_factory=dict)
    status: str = "active"


class OfficeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    code: str | None = Field(default=None, min_length=1, max_length=40)
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    geofence_radius_m: int | None = Field(default=None, ge=10, le=5000)
    max_gps_accuracy_m: int | None = Field(default=None, ge=5, le=200)
    timezone: str | None = None
    weekly_off: list[Any] | None = None
    policy: dict[str, Any] | None = None
    status: str | None = None


class OfficeOut(BaseModel):
    id: str
    organization_id: str
    name: str
    code: str
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    geofence_radius_m: int
    max_gps_accuracy_m: int
    timezone: str
    weekly_off: list[Any] = Field(default_factory=list)
    policy: dict[str, Any] = Field(default_factory=dict)
    status: str


class DepartmentIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    parent_id: str | None = None


class DepartmentOut(BaseModel):
    id: str
    name: str
    parent_id: str | None
    organization_id: str


class DesignationIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    level: int = 0


class DesignationOut(BaseModel):
    id: str
    name: str
    level: int
    organization_id: str
