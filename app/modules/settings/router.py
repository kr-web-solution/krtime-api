"""Org settings + optional MFA (TOTP) enrollment for admins."""

from __future__ import annotations

import hashlib
import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.core.config import get_settings

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


class OrgSettingsOut(BaseModel):
    app_name: str
    default_timezone: str
    default_locale: str
    smtp_configured: bool
    fcm_configured: bool
    s3_configured: bool


class MfaSetupOut(BaseModel):
    secret: str
    otpauth_url: str
    detail: str


class MfaVerifyIn(BaseModel):
    secret: str = Field(min_length=16)
    code: str = Field(min_length=6, max_length=8)


@router.get("/org", response_model=OrgSettingsOut)
async def org_settings(
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> OrgSettingsOut:
    from app.modules.notifications import push as fcm

    s = get_settings()
    return OrgSettingsOut(
        app_name=s.app_name,
        default_timezone=s.default_timezone,
        default_locale=s.default_locale,
        smtp_configured=s.smtp_configured,
        fcm_configured=fcm.fcm_configured(),
        s3_configured=s.s3_configured,
    )


@router.post("/mfa/setup", response_model=MfaSetupOut)
async def mfa_setup(
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> MfaSetupOut:
    """Issue a TOTP secret. Client must confirm with /mfa/verify before enforcing."""
    try:
        import pyotp
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="pyotp not installed") from exc
    secret = pyotp.random_base32()
    totp = pyotp.TOTP(secret)
    url = totp.provisioning_uri(name=current.user.email, issuer_name=get_settings().app_name)
    return MfaSetupOut(
        secret=secret,
        otpauth_url=url,
        detail="Scan in authenticator app, then POST /mfa/verify with secret+code",
    )


@router.post("/mfa/verify")
async def mfa_verify(
    payload: MfaVerifyIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> dict[str, str]:
    try:
        import pyotp
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="pyotp not installed") from exc
    totp = pyotp.TOTP(payload.secret)
    if not totp.verify(payload.code, valid_window=1):
        raise HTTPException(status_code=400, detail="Invalid MFA code")
    digest = hmac.new(
        get_settings().jwt_secret.encode(),
        payload.secret.encode(),
        hashlib.sha256,
    ).hexdigest()
    # Enrollment recorded in audit until a dedicated mfa_secret column ships.
    from app.modules.audit.service import write_audit

    await write_audit(
        db,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        action="mfa.enrolled",
        entity_type="user",
        entity_id=str(current.user.id),
        after={"mfa_secret_hmac": digest[:16]},
    )
    await db.commit()
    return {"status": "ok", "detail": "MFA verified and enrollment recorded"}
