"""Hash-chained audit log writer."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


def _canonical(data: Any) -> str:
    return json.dumps(data, sort_keys=True, default=str, separators=(",", ":"))


def compute_row_hash(*, prev_hash: str | None, payload: dict[str, Any]) -> str:
    material = (prev_hash or "") + _canonical(payload)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


async def write_audit(
    db: AsyncSession,
    *,
    organization_id: UUID | None,
    actor_user_id: UUID | None,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    request_id: str | None = None,
) -> AuditLog:
    last = await db.scalar(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(1))
    prev_hash = last.row_hash if last else None
    created_at = datetime.now(UTC)
    payload = {
        "organization_id": str(organization_id) if organization_id else None,
        "actor_user_id": str(actor_user_id) if actor_user_id else None,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "before": before,
        "after": after,
        "created_at": created_at.isoformat(),
    }
    row_hash = compute_row_hash(prev_hash=prev_hash, payload=payload)
    row = AuditLog(
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before,
        after=after,
        ip=ip,
        user_agent=user_agent,
        request_id=request_id,
        created_at=created_at,
        prev_hash=prev_hash,
        row_hash=row_hash,
    )
    db.add(row)
    await db.flush()
    return row


async def verify_chain(db: AsyncSession, *, limit: int = 500) -> tuple[bool, str | None]:
    rows = (
        await db.scalars(select(AuditLog).order_by(AuditLog.created_at.asc()).limit(limit))
    ).all()
    prev: str | None = None
    for row in rows:
        payload = {
            "organization_id": str(row.organization_id) if row.organization_id else None,
            "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "before": row.before,
            "after": row.after,
            "created_at": row.created_at.isoformat(),
        }
        expected = compute_row_hash(prev_hash=prev, payload=payload)
        if row.prev_hash != prev or row.row_hash != expected:
            return False, str(row.id)
        prev = row.row_hash
    return True, None
