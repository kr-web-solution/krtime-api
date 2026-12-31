from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator


class LoginIn(BaseModel):
    """Login with phone (preferred) or email. `email` kept for older clients."""

    password: str = Field(min_length=1, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    identifier: str | None = Field(
        default=None,
        max_length=255,
        description="Phone or email — preferred single field",
    )

    @model_validator(mode="after")
    def require_login_id(self) -> LoginIn:
        if not (self.identifier or self.phone or self.email):
            raise ValueError("Phone or email is required")
        return self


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
    phone: str | None = None
    gender: str | None = None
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


class SignupIn(BaseModel):
    """Owner signup — required owner + company; rich optional business profile."""

    # Step 1 — account (required): name + phone + gender are the core user fields
    owner_full_name: str = Field(min_length=2, max_length=160)
    owner_phone: str = Field(min_length=8, max_length=32)
    owner_gender: str = Field(min_length=2, max_length=32)
    owner_password: str = Field(min_length=8, max_length=200)
    owner_email: EmailStr | None = None
    accept_terms: bool = False

    @field_validator("owner_gender")
    @classmethod
    def gender_ok(cls, v: str) -> str:
        g = (v or "").strip().lower()
        if g not in {"male", "female", "other", "prefer_not"}:
            raise ValueError("gender must be male, female, other, or prefer_not")
        return g

    # Step 2 — business identity
    company_name: str = Field(min_length=2, max_length=160)
    legal_name: str | None = Field(default=None, max_length=200)
    trade_name: str | None = Field(default=None, max_length=160)
    company_code: str | None = Field(default=None, max_length=40)
    industry_profile: str = Field(default="office", max_length=40)
    company_size: str | None = Field(default=None, max_length=40)
    business_type: str | None = Field(default=None, max_length=80)
    website: str | None = Field(default=None, max_length=255)
    established_year: int | None = Field(default=None, ge=1800, le=2100)

    # Step 3 — location & ops
    country: str = Field(default="IN", max_length=8)
    state: str | None = Field(default=None, max_length=80)
    city: str | None = Field(default=None, max_length=80)
    postal_code: str | None = Field(default=None, max_length=20)
    street_address: str | None = Field(default=None, max_length=500)
    timezone: str = Field(default="Asia/Kolkata", max_length=64)
    currency: str = Field(default="INR", max_length=8)
    weekly_off: list[int] | None = None
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=32)

    # Step 4 — first workplace
    office_name: str | None = Field(default=None, max_length=160)
    office_code: str | None = Field(default=None, max_length=40)
    office_address: str | None = Field(default=None, max_length=500)
    office_lat: float | None = None
    office_lng: float | None = None
    geofence_radius_m: int | None = Field(default=100, ge=10, le=5000)
    max_gps_accuracy_m: int | None = Field(default=30, ge=5, le=200)
    require_face: bool = True

    # Step 5 — legal / tax (optional)
    registration_number: str | None = Field(default=None, max_length=80)
    tax_id: str | None = Field(default=None, max_length=80)
    pan: str | None = Field(default=None, max_length=20)

    # Optional structure seeds
    departments: list[str] | None = None
    designations: list[dict] | list[str] | None = None

    # Clears persisted wizard draft after successful create
    signup_session_token: str | None = Field(default=None, max_length=64)


class SignupOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    must_change_password: bool = False
    refresh_token: str | None = None
    organization: dict
    office: dict
    user: dict


class SignupDraftIn(BaseModel):
    session_token: str | None = Field(default=None, max_length=64)
    step: int = Field(ge=0, le=20)
    payload: dict = Field(default_factory=dict)


class SignupDraftOut(BaseModel):
    session_token: str
    step: int
    payload: dict
    expires_at: str
