"""Public owner signup — creates org, HQ office, roles, trial, and Super Admin."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    create_access_token,
    hash_password,
    new_refresh_token,
    validate_password_strength,
)
from app.models import (
    ConsentNotice,
    Department,
    Designation,
    Office,
    Organization,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    User,
    UserRole,
)
from app.models.workforce import OrganizationSubscription, SubscriptionPlan
from app.modules.industry.router import PROFILES
from app.modules.rbac.catalog import PERMISSION_CATALOG


def _slug_code(name: str) -> str:
    raw = re.sub(r"[^A-Za-z0-9]+", "", name.upper())[:8] or "ORG"
    return raw


async def _unique_org_code(db: AsyncSession, base: str) -> str:
    code = base
    n = 0
    while True:
        exists = await db.scalar(select(Organization.id).where(Organization.code == code))
        if exists is None:
            return code
        n += 1
        code = f"{base[:6]}{n}"[:40]


async def signup_owner(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    ip: str | None,
    user_agent: str | None,
) -> dict[str, Any]:
    from app.core.phone import normalize_phone, phone_as_email, validate_gender

    password = str(payload["owner_password"])
    full_name = str(payload["owner_full_name"]).strip()
    company_name = str(payload["company_name"]).strip()
    phone = normalize_phone(payload.get("owner_phone"))
    gender = validate_gender(payload.get("owner_gender"))
    if not phone:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Valid mobile number is required")
    if not gender:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Gender is required (male, female, other, prefer_not)",
        )

    raw_email = payload.get("owner_email")
    email = (
        str(raw_email).strip().lower()
        if raw_email
        else phone_as_email(phone)
    )

    err = validate_password_strength(password)
    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)

    phone_taken = await db.scalar(
        select(User.id).where(User.phone == phone, User.deleted_at.is_(None))
    )
    if phone_taken is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Mobile number already registered")

    if raw_email:
        taken = await db.scalar(select(User.id).where(User.email == email, User.deleted_at.is_(None)))
        if taken is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    industry = str(payload.get("industry_profile") or "office")
    if industry not in PROFILES:
        industry = "office"
    profile_meta = PROFILES[industry]

    code = await _unique_org_code(db, _slug_code(payload.get("company_code") or company_name))
    timezone = str(payload.get("timezone") or "Asia/Kolkata")
    currency = str(payload.get("currency") or "INR")

    settings: dict[str, Any] = {
        "legal_name": payload.get("legal_name") or company_name,
        "trade_name": payload.get("trade_name") or company_name,
        "company_size": payload.get("company_size"),
        "website": payload.get("website"),
        "owner_phone": phone,
        "owner_gender": gender,
        "contact_email": payload.get("contact_email") or (email if raw_email else None),
        "contact_phone": payload.get("contact_phone") or phone,
        "country": payload.get("country") or "IN",
        "state": payload.get("state"),
        "city": payload.get("city"),
        "postal_code": payload.get("postal_code"),
        "street_address": payload.get("street_address"),
        "registration_number": payload.get("registration_number"),
        "tax_id": payload.get("tax_id"),  # GSTIN / VAT
        "pan": payload.get("pan"),
        "business_type": payload.get("business_type"),
        "established_year": payload.get("established_year"),
        "signup_completed_at": datetime.now(UTC).isoformat(),
        "onboarding": {"source": "owner_signup", "version": 1},
    }

    org = Organization(
        id=uuid.uuid4(),
        name=company_name,
        code=code,
        timezone=timezone,
        currency=currency,
        settings=settings,
        status="active",
        industry_profile=industry,
        feature_flags=dict(profile_meta.get("flags") or {}),
    )
    db.add(org)
    await db.flush()

    office_name = str(payload.get("office_name") or f"{company_name} HQ").strip()
    office_code = str(payload.get("office_code") or "HQ").strip().upper()[:40]
    address_parts = [
        payload.get("street_address"),
        payload.get("city"),
        payload.get("state"),
        payload.get("postal_code"),
        payload.get("country"),
    ]
    address = payload.get("office_address") or ", ".join(
        str(p).strip() for p in address_parts if p
    )
    weekly_off = payload.get("weekly_off")
    if not isinstance(weekly_off, list):
        weekly_off = [6]  # Sunday default (0=Mon)

    office = Office(
        id=uuid.uuid4(),
        organization_id=org.id,
        name=office_name,
        code=office_code,
        address=address or None,
        lat=Decimal(str(payload["office_lat"])) if payload.get("office_lat") is not None else None,
        lng=Decimal(str(payload["office_lng"])) if payload.get("office_lng") is not None else None,
        geofence_radius_m=int(payload.get("geofence_radius_m") or 100),
        max_gps_accuracy_m=int(payload.get("max_gps_accuracy_m") or 30),
        timezone=timezone,
        weekly_off=weekly_off,
        policy={
            "require_face": bool(payload.get("require_face", True)),
            "wage_default": profile_meta.get("wage_default", "monthly"),
        },
        status="active",
    )
    db.add(office)

    for dept_name in payload.get("departments") or ["Operations", "HR"]:
        name = str(dept_name).strip()
        if len(name) >= 2:
            db.add(Department(id=uuid.uuid4(), organization_id=org.id, name=name[:120]))

    for desig in payload.get("designations") or [
        {"name": "Owner", "level": 0},
        {"name": "Manager", "level": 1},
        {"name": "Staff", "level": 2},
    ]:
        if isinstance(desig, str):
            db.add(
                Designation(id=uuid.uuid4(), organization_id=org.id, name=desig[:120], level=0)
            )
        elif isinstance(desig, dict) and desig.get("name"):
            db.add(
                Designation(
                    id=uuid.uuid4(),
                    organization_id=org.id,
                    name=str(desig["name"])[:120],
                    level=int(desig.get("level") or 0),
                )
            )

    # Ensure permission rows exist
    existing_codes = {p.code for p in await db.scalars(select(Permission))}
    for pdef in PERMISSION_CATALOG:
        if pdef.code not in existing_codes:
            db.add(
                Permission(
                    code=pdef.code,
                    module=pdef.module,
                    description=pdef.description,
                    allowed_scopes=list(pdef.allowed_scopes),
                )
            )
    await db.flush()

    sa_role = Role(
        id=uuid.uuid4(),
        organization_id=org.id,
        name="Super Admin",
        description="Organization owner — full control.",
        is_system_template=True,
        is_active=True,
        is_super_admin=True,
        sort_order=0,
    )
    oa_role = Role(
        id=uuid.uuid4(),
        organization_id=org.id,
        name="Office Manager",
        description="Runs one office day to day.",
        is_system_template=True,
        is_active=True,
        is_super_admin=False,
        sort_order=10,
    )
    worker_role = Role(
        id=uuid.uuid4(),
        organization_id=org.id,
        name="Worker",
        description="Attendance, leave, and payslips.",
        is_system_template=True,
        is_active=True,
        is_super_admin=False,
        sort_order=20,
    )
    db.add_all([sa_role, oa_role, worker_role])
    await db.flush()

    for p in await db.scalars(select(Permission)):
        db.add(
            RolePermission(
                role_id=sa_role.id,
                permission_code=p.code,
                max_scope="ORGANIZATION",
            )
        )

    office_mgr_perms = [
        ("offices.view", "OFFICE"),
        ("employees.view", "OFFICE"),
        ("employees.create", "OFFICE"),
        ("employees.update", "OFFICE"),
        ("attendance.view", "OFFICE"),
        ("attendance.correct", "OFFICE"),
        ("presence.view", "OFFICE"),
        ("leave.approve", "TEAM"),
        ("leave.view", "OFFICE"),
        ("devices.view", "OFFICE"),
        ("devices.approve", "OFFICE"),
        ("kiosks.manage", "OFFICE"),
        ("shifts.manage", "ORGANIZATION"),
        ("regularization.approve", "TEAM"),
    ]
    for code, scope in office_mgr_perms:
        db.add(RolePermission(role_id=oa_role.id, permission_code=code, max_scope=scope))

    worker_perms = [
        ("attendance.view", "OWN"),
        ("leave.request", "OWN"),
        ("leave.view", "OWN"),
        ("regularization.request", "OWN"),
        ("payslips.view", "OWN"),
        ("payslips.download", "OWN"),
        ("reimbursements.request", "OWN"),
    ]
    for code, scope in worker_perms:
        db.add(RolePermission(role_id=worker_role.id, permission_code=code, max_scope=scope))

    user = User(
        id=uuid.uuid4(),
        organization_id=org.id,
        email=email,
        phone=phone,
        gender=gender,
        full_name=full_name,
        password_hash=hash_password(password),
        status="active",
        must_change_password=False,
    )
    db.add(user)
    await db.flush()
    db.add(
        UserRole(
            user_id=user.id,
            role_id=sa_role.id,
            scope_type="ORGANIZATION",
            effective_from=date.today(),
            assigned_by=None,
        )
    )

    db.add(
        ConsentNotice(
            organization_id=org.id,
            consent_type="privacy",
            version="1.0",
            title="Privacy & attendance consent",
            body=(
                "KRTime processes attendance evidence for workforce management. "
                "Have a qualified professional review wording for your jurisdiction."
            ),
            is_current=True,
        )
    )

    plan = await db.scalar(
        select(SubscriptionPlan).where(SubscriptionPlan.code == "starter")
    )
    now = datetime.now(UTC)
    db.add(
        OrganizationSubscription(
            id=uuid.uuid4(),
            organization_id=org.id,
            plan_id=plan.id if plan else None,
            status="trial",
            seat_limit=plan.seat_limit if plan else 25,
            current_period_end=date.today() + timedelta(days=14),
            meta={"source": "signup"},
            created_at=now,
            updated_at=now,
        )
    )

    session_id = uuid.uuid4()
    raw_refresh, refresh_hash = new_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=refresh_hash,
            expires_at=datetime.now(UTC) + timedelta(days=14),
            created_ip=ip,
            user_agent=user_agent,
            created_at=datetime.now(UTC),
        )
    )
    access = create_access_token(
        user_id=user.id,
        organization_id=org.id,
        session_id=session_id,
        token_version=user.token_version,
    )
    await db.commit()

    return {
        "access_token": access,
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "expires_in": 600,
        "must_change_password": False,
        "organization": {
            "id": str(org.id),
            "name": org.name,
            "code": org.code,
            "industry_profile": org.industry_profile,
        },
        "office": {"id": str(office.id), "name": office.name, "code": office.code},
        "user": {
            "id": str(user.id),
            "email": user.email,
            "phone": user.phone,
            "gender": user.gender,
            "full_name": user.full_name,
        },
    }
