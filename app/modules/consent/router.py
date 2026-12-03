from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import ConsentNotice, ConsentRecord, Employee

router = APIRouter(prefix="/api/v1/consent", tags=["consent"])


class NoticeOut(BaseModel):
    id: str
    consent_type: str
    version: str
    title: str
    body: str


class AcceptIn(BaseModel):
    consent_type: str
    version: str
    device_id: str | None = None


class MessageOut(BaseModel):
    message: str


@router.get("/current", response_model=list[NoticeOut])
async def current_notices(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[NoticeOut]:
    rows = (
        await db.scalars(
            select(ConsentNotice).where(
                ConsentNotice.organization_id == current.actor.organization_id,
                ConsentNotice.is_current.is_(True),
            )
        )
    ).all()
    return [
        NoticeOut(
            id=str(r.id),
            consent_type=r.consent_type,
            version=r.version,
            title=r.title,
            body=r.body,
        )
        for r in rows
    ]


current_notices.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.post("/accept", response_model=MessageOut)
async def accept_consent(
    payload: AcceptIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> MessageOut:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile linked")
    notice = await db.scalar(
        select(ConsentNotice).where(
            ConsentNotice.organization_id == current.actor.organization_id,
            ConsentNotice.consent_type == payload.consent_type,
            ConsentNotice.version == payload.version,
            ConsentNotice.is_current.is_(True),
        )
    )
    if notice is None:
        raise HTTPException(status_code=404, detail="Notice not found")
    db.add(
        ConsentRecord(
            employee_id=emp.id,
            consent_type=payload.consent_type,
            version=payload.version,
            accepted_at=datetime.now(UTC),
            ip=request.client.host if request.client else None,
            device_id=payload.device_id,
        )
    )
    await db.commit()
    return MessageOut(message="Consent recorded")


accept_consent.__permission__ = "authenticated"  # type: ignore[attr-defined]


@router.get("/records", response_model=list[dict])
async def list_records(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("consent.view"))],
) -> list[dict]:
    rows = (
        await db.scalars(
            select(ConsentRecord)
            .join(Employee, Employee.id == ConsentRecord.employee_id)
            .where(Employee.organization_id == current.actor.organization_id)
            .order_by(ConsentRecord.accepted_at.desc())
            .limit(100)
        )
    ).all()
    return [
        {
            "employee_id": str(r.employee_id),
            "consent_type": r.consent_type,
            "version": r.version,
            "accepted_at": r.accepted_at.isoformat(),
        }
        for r in rows
    ]


class NoticeAdminOut(BaseModel):
    id: str
    consent_type: str
    version: str
    title: str
    body: str
    is_current: bool


class PublishNoticeIn(BaseModel):
    consent_type: str = Field(pattern="^(privacy|monitoring)$")
    version: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=8, max_length=20000)
    make_current: bool = True


@router.get("/notices", response_model=list[NoticeAdminOut])
async def list_notices(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("consent.view"))],
) -> list[NoticeAdminOut]:
    rows = (
        await db.scalars(
            select(ConsentNotice)
            .where(ConsentNotice.organization_id == current.actor.organization_id)
            .order_by(ConsentNotice.consent_type, ConsentNotice.created_at.desc())
        )
    ).all()
    return [
        NoticeAdminOut(
            id=str(r.id),
            consent_type=r.consent_type,
            version=r.version,
            title=r.title,
            body=r.body,
            is_current=r.is_current,
        )
        for r in rows
    ]


list_notices.__permission__ = "consent.view"  # type: ignore[attr-defined]


@router.post("/notices", response_model=NoticeAdminOut, status_code=201)
async def publish_notice(
    payload: PublishNoticeIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("settings.manage"))],
) -> NoticeAdminOut:
    """Publish (or supersede) a privacy/monitoring consent notice for the org."""
    from sqlalchemy import update

    existing = await db.scalar(
        select(ConsentNotice).where(
            ConsentNotice.organization_id == current.actor.organization_id,
            ConsentNotice.consent_type == payload.consent_type,
            ConsentNotice.version == payload.version,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Version already exists for this type")

    if payload.make_current:
        await db.execute(
            update(ConsentNotice)
            .where(
                ConsentNotice.organization_id == current.actor.organization_id,
                ConsentNotice.consent_type == payload.consent_type,
                ConsentNotice.is_current.is_(True),
            )
            .values(is_current=False)
        )

    row = ConsentNotice(
        organization_id=current.actor.organization_id,
        consent_type=payload.consent_type,
        version=payload.version,
        title=payload.title,
        body=payload.body,
        is_current=payload.make_current,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return NoticeAdminOut(
        id=str(row.id),
        consent_type=row.consent_type,
        version=row.version,
        title=row.title,
        body=row.body,
        is_current=row.is_current,
    )


publish_notice.__permission__ = "settings.manage"  # type: ignore[attr-defined]
