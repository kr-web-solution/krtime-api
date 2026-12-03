from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import User
from app.modules.notifications import service as notif_service
from app.modules.notifications.schemas import (
    NotificationOut,
    PushTokenIn,
    TestNotificationIn,
)

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationOut])
async def list_notifications(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    unread_only: bool = False,
) -> list[NotificationOut]:
    rows = await notif_service.list_for_user(
        db, user_id=current.user.id, unread_only=unread_only
    )
    return [
        NotificationOut(
            id=str(r.id),
            kind=r.kind,
            title=r.title,
            body=r.body,
            data=r.data or {},
            read_at=r.read_at.isoformat() if r.read_at else None,
            created_at=r.created_at.isoformat(),
            push_status=r.push_status,
        )
        for r in rows
    ]


list_notifications.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/unread-count")
async def unread_count(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, int]:
    n = await notif_service.unread_count(db, user_id=current.user.id)
    return {"count": n}


unread_count.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/{notification_id}/read", status_code=204, response_class=Response)
async def mark_read(
    notification_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> Response:
    await notif_service.mark_read(
        db, user_id=current.user.id, notification_id=notification_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


mark_read.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/read-all")
async def mark_all_read(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, int]:
    n = await notif_service.mark_all_read(db, user_id=current.user.id)
    return {"marked": n}


mark_all_read.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/push-token")
async def register_push(
    payload: PushTokenIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> dict[str, str]:
    await notif_service.register_push_token(
        db,
        user_id=current.user.id,
        device_id=payload.device_id,
        token=payload.token,
    )
    return {"status": "ok"}


register_push.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.delete("/push-token/{device_id}", status_code=204, response_class=Response)
async def delete_push(
    device_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> Response:
    await notif_service.remove_push_token(
        db, user_id=current.user.id, device_id=device_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


delete_push.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/test", response_model=NotificationOut)
async def send_test(
    payload: TestNotificationIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("users.manage"))],
) -> NotificationOut:
    try:
        target_id = UUID(payload.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid user_id") from exc

    target = await db.get(User, target_id)
    if (
        target is None
        or target.deleted_at is not None
        or target.organization_id != current.actor.organization_id
    ):
        raise HTTPException(status_code=404, detail="User not found")

    row = await notif_service.notify_test(
        db,
        user_id=target.id,
        organization_id=current.actor.organization_id,
        sender_name=current.user.full_name or current.user.email,
    )
    return NotificationOut(
        id=str(row.id),
        kind=row.kind,
        title=row.title,
        body=row.body,
        data=row.data or {},
        read_at=row.read_at.isoformat() if row.read_at else None,
        created_at=row.created_at.isoformat(),
        push_status=row.push_status,
    )
