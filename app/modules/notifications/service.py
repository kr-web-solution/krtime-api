"""In-app notifications + optional FCM push (WhatsApp / COC-style alerts)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Notification, PushToken
from app.modules.notifications import push as fcm


# kind → Android channel priority (high = Clash-like heads-up)
HIGH_PRIORITY_KINDS = {
    "attendance.checkin",
    "attendance.checkout",
    "attendance.late",
    "devices.approved",
    "devices.rejected",
    "presence.left_geofence",
    "system.test",
    "leave.decided",
    "attendance.digest",
}


async def notify(
    db: AsyncSession,
    *,
    user_id: UUID,
    organization_id: UUID | None,
    kind: str,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
    commit: bool = False,
) -> Notification:
    tokens = list(
        await db.scalars(select(PushToken).where(PushToken.user_id == user_id))
    )
    row = Notification(
        user_id=user_id,
        organization_id=organization_id,
        kind=kind,
        title=title,
        body=body,
        data={
            **(data or {}),
            "kind": kind,
            "priority": "high" if kind in HIGH_PRIORITY_KINDS else "default",
        },
        created_at=datetime.now(UTC),
        push_status="queued" if tokens else "skipped",
        email_status="skipped",
    )
    db.add(row)
    await db.flush()

    if tokens and fcm.fcm_configured():
        priority = "high" if kind in HIGH_PRIORITY_KINDS else "normal"
        sent_any = False
        for tok in tokens:
            ok = await fcm.send_fcm(
                token=tok.token,
                title=title,
                body=body,
                data=row.data,
                priority=priority,
                notif_id=str(row.id),
            )
            sent_any = sent_any or ok
        row.push_status = "sent" if sent_any else "queued"
    elif tokens:
        # Client will poll and show local WhatsApp/COC-style notification.
        row.push_status = "queued"

    if commit:
        await db.commit()
        await db.refresh(row)
    return row


async def notify_attendance(
    db: AsyncSession,
    *,
    user_id: UUID,
    organization_id: UUID,
    purpose: str,
    office_name: str,
    late_minutes: int = 0,
) -> None:
    """Clash-style alert after successful punch."""
    if purpose == "CHECKIN":
        if late_minutes > 0:
            await notify(
                db,
                user_id=user_id,
                organization_id=organization_id,
                kind="attendance.late",
                title="⏰ Late check-in",
                body=f"Checked in at {office_name} · {late_minutes} min late",
                data={"office": office_name, "late_minutes": late_minutes},
            )
        else:
            await notify(
                db,
                user_id=user_id,
                organization_id=organization_id,
                kind="attendance.checkin",
                title="✅ Checked in",
                body=f"You're in at {office_name}. Have a great day!",
                data={"office": office_name},
            )
    else:
        await notify(
            db,
            user_id=user_id,
            organization_id=organization_id,
            kind="attendance.checkout",
            title="👋 Checked out",
            body=f"Checked out from {office_name}. See you tomorrow!",
            data={"office": office_name},
        )


async def notify_test(
    db: AsyncSession,
    *,
    user_id: UUID,
    organization_id: UUID,
    sender_name: str,
) -> Notification:
    """Admin-triggered Clash-style heads-up for verifying phone alerts."""
    return await notify(
        db,
        user_id=user_id,
        organization_id=organization_id,
        kind="system.test",
        title="KRTime test alert",
        body=f"Test from {sender_name}. If you see this, notifications work!",
        data={"source": "admin_test"},
        commit=True,
    )


async def notify_device_decision(
    db: AsyncSession,
    *,
    user_id: UUID,
    organization_id: UUID,
    approved: bool,
    label: str | None,
) -> None:
    if approved:
        await notify(
            db,
            user_id=user_id,
            organization_id=organization_id,
            kind="devices.approved",
            title="📱 Phone approved",
            body=f"{label or 'This device'} is now trusted. You can check in.",
            data={"label": label or ""},
        )
    else:
        await notify(
            db,
            user_id=user_id,
            organization_id=organization_id,
            kind="devices.rejected",
            title="Phone not approved",
            body="Your device request was rejected. Contact your manager.",
            data={"label": label or ""},
        )


async def register_push_token(
    db: AsyncSession, *, user_id: UUID, device_id: str, token: str
) -> PushToken:
    row = await db.scalar(
        select(PushToken).where(
            PushToken.user_id == user_id, PushToken.device_id == device_id
        )
    )
    if row:
        row.token = token
    else:
        row = PushToken(user_id=user_id, device_id=device_id, token=token)
        db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def remove_push_token(db: AsyncSession, *, user_id: UUID, device_id: str) -> None:
    row = await db.scalar(
        select(PushToken).where(
            PushToken.user_id == user_id, PushToken.device_id == device_id
        )
    )
    if row:
        await db.delete(row)
        await db.commit()


async def list_for_user(
    db: AsyncSession, *, user_id: UUID, limit: int = 50, unread_only: bool = False
) -> list[Notification]:
    q = select(Notification).where(Notification.user_id == user_id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    rows = (
        await db.scalars(
            q.order_by(Notification.created_at.desc()).limit(min(limit, 100))
        )
    ).all()
    return list(rows)


async def unread_count(db: AsyncSession, *, user_id: UUID) -> int:
    n = await db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
    )
    return int(n or 0)


async def mark_read(db: AsyncSession, *, user_id: UUID, notification_id: UUID) -> None:
    row = await db.get(Notification, notification_id)
    if row and row.user_id == user_id and row.read_at is None:
        row.read_at = datetime.now(UTC)
        await db.commit()


async def mark_all_read(db: AsyncSession, *, user_id: UUID) -> int:
    result = await db.execute(
        update(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    await db.commit()
    return int(result.rowcount or 0)
