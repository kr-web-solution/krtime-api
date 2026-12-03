from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import AuditLog
from app.modules.audit.service import verify_chain

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


class AuditOut(BaseModel):
    id: str
    action: str
    entity_type: str
    entity_id: str | None
    actor_user_id: str | None
    created_at: str
    row_hash: str


class VerifyOut(BaseModel):
    ok: bool
    broken_at: str | None


@router.get("", response_model=list[AuditOut])
async def list_audit(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("audit.view"))],
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AuditOut]:
    rows = (
        await db.scalars(
            select(AuditLog)
            .where(AuditLog.organization_id == current.actor.organization_id)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        AuditOut(
            id=str(r.id),
            action=r.action,
            entity_type=r.entity_type,
            entity_id=r.entity_id,
            actor_user_id=str(r.actor_user_id) if r.actor_user_id else None,
            created_at=r.created_at.isoformat(),
            row_hash=r.row_hash,
        )
        for r in rows
    ]


@router.post("/verify-chain", response_model=VerifyOut)
async def audit_verify(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("audit.view"))],
) -> VerifyOut:
    ok, broken = await verify_chain(db)
    return VerifyOut(ok=ok, broken_at=broken)
