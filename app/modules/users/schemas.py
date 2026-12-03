from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=160)
    password: str = Field(min_length=8, max_length=128)
    must_change_password: bool = True


class UserUpdate(BaseModel):
    email: EmailStr | None = None
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    status: str | None = Field(default=None, pattern="^(active|disabled|locked)$")
    must_change_password: bool | None = None


class UserRoleSummary(BaseModel):
    assignment_id: str
    role_id: str
    role_name: str
    scope_type: str
    scope_office_id: str | None


class UserOut(BaseModel):
    id: str
    email: str
    full_name: str
    status: str
    must_change_password: bool
    roles: list[UserRoleSummary] = Field(default_factory=list)
