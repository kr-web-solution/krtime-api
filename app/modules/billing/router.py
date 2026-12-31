"""SaaS subscription plans, seat limits, billing webhooks, WhatsApp queue."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import Employee
from app.models.workforce import (
    OrganizationSubscription,
    SubscriptionPlan,
    WhatsAppMessageLog,
)
from app.modules.screens import cache as screen_cache

router = APIRouter(prefix="/api/v1/billing", tags=["billing"])
wa_router = APIRouter(prefix="/api/v1/whatsapp", tags=["whatsapp"])


class SubscribeIn(BaseModel):
    plan_code: str


class WebhookIn(BaseModel):
    event: str
    external_subscription_id: str | None = None
    external_customer_id: str | None = None
    status: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class WhatsAppSendIn(BaseModel):
    phone: str
    template: str
    employee_id: UUID | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


@router.get("/plans")
async def list_plans(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(SubscriptionPlan).where(SubscriptionPlan.is_active.is_(True)).order_by(SubscriptionPlan.price_monthly)
    )
    return [
        {
            "id": str(p.id),
            "code": p.code,
            "name": p.name,
            "seat_limit": p.seat_limit,
            "price_monthly": str(p.price_monthly),
            "features": p.features,
        }
        for p in rows
    ]


list_plans.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/subscription")
async def my_subscription(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("org.view"))],
) -> dict[str, Any]:
    org_id = current.actor.organization_id
    sub = await db.scalar(
        select(OrganizationSubscription).where(OrganizationSubscription.organization_id == org_id)
    )
    seats_used = int(
        await db.scalar(
            select(func.count())
            .select_from(Employee)
            .where(
                Employee.organization_id == org_id,
                Employee.employment_status == "active",
                Employee.deleted_at.is_(None),
            )
        )
        or 0
    )
    plan = await db.get(SubscriptionPlan, sub.plan_id) if sub and sub.plan_id else None
    return {
        "status": sub.status if sub else "trial",
        "seat_limit": sub.seat_limit if sub else 25,
        "seats_used": seats_used,
        "seats_remaining": max(0, (sub.seat_limit if sub else 25) - seats_used),
        "current_period_end": sub.current_period_end.isoformat() if sub and sub.current_period_end else None,
        "plan": (
            {"code": plan.code, "name": plan.name, "features": plan.features}
            if plan
            else {"code": "starter", "name": "Starter", "features": {}}
        ),
        "generated_at": datetime.now(UTC).isoformat(),
    }


@router.post("/subscribe")
async def subscribe(
    payload: SubscribeIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("org.update"))],
) -> dict[str, Any]:
    plan = await db.scalar(
        select(SubscriptionPlan).where(
            SubscriptionPlan.code == payload.plan_code,
            SubscriptionPlan.is_active.is_(True),
        )
    )
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    org_id = current.actor.organization_id
    now = datetime.now(UTC)
    sub = await db.scalar(
        select(OrganizationSubscription).where(OrganizationSubscription.organization_id == org_id)
    )
    if sub is None:
        sub = OrganizationSubscription(
            id=uuid4(),
            organization_id=org_id,
            plan_id=plan.id,
            status="pending_payment",
            seat_limit=plan.seat_limit,
            current_period_end=None,
            meta={"requested_plan": plan.code, "requested_at": now.isoformat()},
            created_at=now,
            updated_at=now,
        )
        db.add(sub)
    else:
        sub.plan_id = plan.id
        sub.status = "pending_payment"
        sub.seat_limit = plan.seat_limit
        sub.meta = {**(sub.meta or {}), "requested_plan": plan.code, "requested_at": now.isoformat()}
        sub.updated_at = now
    await db.commit()
    await screen_cache.invalidate(org_id, "owner-dashboard")
    return {
        "status": sub.status,
        "plan_code": plan.code,
        "seat_limit": sub.seat_limit,
        "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None,
        "requires_payment": True,
    }


@router.post("/webhooks")
async def billing_webhook(
    request: Request,
    payload: WebhookIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    x_billing_signature: Annotated[str | None, Header(alias="X-Billing-Signature")] = None,
) -> dict[str, str]:
    """Provider-agnostic webhook sink — requires HMAC-SHA256 signature verification."""
    settings = get_settings()
    secret = (settings.billing_webhook_secret or "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="Billing webhook secret not configured")
    raw_body = await request.body()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = (x_billing_signature or "").strip().removeprefix("sha256=")
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    if not payload.external_subscription_id and not payload.external_customer_id:
        raise HTTPException(status_code=400, detail="Missing external id")
    q = select(OrganizationSubscription)
    if payload.external_subscription_id:
        q = q.where(
            OrganizationSubscription.external_subscription_id == payload.external_subscription_id
        )
    else:
        q = q.where(OrganizationSubscription.external_customer_id == payload.external_customer_id)
    sub = await db.scalar(q)
    if sub is None:
        return {"status": "ignored"}
    if payload.status:
        sub.status = payload.status
        if payload.status == "active":
            sub.current_period_end = date.today() + timedelta(days=30)
    sub.meta = {**(sub.meta or {}), "last_event": payload.event, **payload.meta}
    sub.updated_at = datetime.now(UTC)
    await db.commit()
    return {"status": "ok"}


billing_webhook.__permission__ = "public"  # type: ignore[attr-defined]


async def assert_seat_available(db: AsyncSession, org_id: UUID) -> None:
    sub = await db.scalar(
        select(OrganizationSubscription).where(OrganizationSubscription.organization_id == org_id)
    )
    limit = sub.seat_limit if sub else 25
    used = int(
        await db.scalar(
            select(func.count())
            .select_from(Employee)
            .where(
                Employee.organization_id == org_id,
                Employee.employment_status == "active",
                Employee.deleted_at.is_(None),
            )
        )
        or 0
    )
    if used >= limit:
        raise HTTPException(status_code=403, detail="SEAT_LIMIT_REACHED")


@wa_router.post("/send")
async def whatsapp_send(
    payload: WhatsAppSendIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("org.update"))],
) -> dict[str, Any]:
    now = datetime.now(UTC)
    row = WhatsAppMessageLog(
        id=uuid4(),
        organization_id=current.actor.organization_id,
        employee_id=payload.employee_id,
        phone=payload.phone,
        template=payload.template,
        payload=payload.payload,
        status="QUEUED",
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.commit()
    # Stay QUEUED until a real WhatsApp Business API provider delivers the message.
    return {"id": str(row.id), "status": row.status, "provider_id": row.provider_id}


@wa_router.get("/logs")
async def whatsapp_logs(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("org.view"))],
) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(WhatsAppMessageLog)
        .where(WhatsAppMessageLog.organization_id == current.actor.organization_id)
        .order_by(WhatsAppMessageLog.created_at.desc())
        .limit(100)
    )
    return [
        {
            "id": str(r.id),
            "phone": r.phone,
            "template": r.template,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
