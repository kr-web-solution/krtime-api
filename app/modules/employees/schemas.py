from __future__ import annotations

from datetime import date

from pydantic import BaseModel, EmailStr, Field


class EmployeeCreate(BaseModel):
    employee_code: str = Field(min_length=1, max_length=40)
    full_name: str = Field(min_length=2, max_length=160)
    phone: str | None = None
    gender: str | None = None
    email: EmailStr | None = None
    department_id: str | None = None
    designation_id: str | None = None
    primary_office_id: str | None = None
    shift_id: str | None = None
    joining_date: date | None = None
    employment_type: str = "full_time"
    create_login: bool = False
    login_password: str | None = None


class EmployeeUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    email: EmailStr | None = None
    phone: str | None = None
    department_id: str | None = None
    designation_id: str | None = None
    primary_office_id: str | None = None
    shift_id: str | None = None
    employment_status: str | None = None
    reporting_manager_id: str | None = None


class EmployeeOut(BaseModel):
    id: str
    # organization_id omitted — always the caller's org (authz already scoped).
    employee_code: str
    full_name: str
    email: str | None
    phone: str | None
    gender: str | None = None
    department_id: str | None
    designation_id: str | None
    primary_office_id: str | None
    shift_id: str | None
    employment_status: str
    employment_type: str
    user_id: str | None
    joining_date: date | None


class AssignmentIn(BaseModel):
    office_id: str
    kind: str = "PRIMARY"
    effective_from: date
    effective_to: date | None = None
    shift_id: str | None = None


class AssignmentOut(BaseModel):
    id: str
    employee_id: str
    office_id: str
    kind: str
    effective_from: date
    effective_to: date | None


class TransferIn(BaseModel):
    office_id: str
    effective_from: date
    reason: str | None = None
    shift_id: str | None = None


class OffboardIn(BaseModel):
    exit_date: date
    reason: str | None = None
