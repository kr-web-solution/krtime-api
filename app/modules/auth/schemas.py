from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    must_change_password: bool = False
    # Native apps persist this for multi-day sessions (web still uses HttpOnly cookie).
    refresh_token: str | None = None


class RefreshIn(BaseModel):
    refresh_token: str | None = None


class MeOut(BaseModel):
    id: str
    email: str
    full_name: str
    organization_id: str
    employee_id: str | None
    must_change_password: bool
    permissions: dict[str, str] = Field(default_factory=dict)
    office_ids: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    is_super_admin: bool = False


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=200)


class MessageOut(BaseModel):
    message: str
