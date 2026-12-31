"""Persist owner signup wizard steps (no passwords stored)."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.phone import normalize_phone
from app.models import SignupDraft

_DRAFT_TTL_DAYS = 7
_PASSWORD_KEYS = frozenset({"owner_password", "password", "confirm_password"})


def _strip_secrets(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k not in _PASSWORD_KEYS}


async def get_draft(db: AsyncSession, *, session_token: str) -> dict[str, Any] | None:
    row = await db.scalar(
        select(SignupDraft).where(SignupDraft.session_token == session_token)
    )
    if row is None:
        return None
    if row.expires_at <= datetime.now(UTC):
        await db.delete(row)
        await db.commit()
        return None
    return {
        "session_token": row.session_token,
        "step": row.step,
        "payload": dict(row.payload or {}),
        "expires_at": row.expires_at.isoformat(),
    }


async def upsert_draft(
    db: AsyncSession,
    *,
    session_token: str | None,
    step: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    token = (session_token or "").strip() or secrets.token_urlsafe(24)
    safe = _strip_secrets(payload)
    phone = normalize_phone(safe.get("owner_phone"))
    expires = datetime.now(UTC) + timedelta(days=_DRAFT_TTL_DAYS)

    row = await db.scalar(select(SignupDraft).where(SignupDraft.session_token == token))
    if row is None:
        row = SignupDraft(
            id=uuid.uuid4(),
            session_token=token,
            step=max(0, int(step)),
            payload=safe,
            owner_phone=phone,
            expires_at=expires,
        )
        db.add(row)
    else:
        if row.expires_at <= datetime.now(UTC):
            row.payload = {}
        row.step = max(0, int(step))
        row.payload = safe
        row.owner_phone = phone
        row.expires_at = expires

    await db.commit()
    await db.refresh(row)
    return {
        "session_token": row.session_token,
        "step": row.step,
        "payload": dict(row.payload or {}),
        "expires_at": row.expires_at.isoformat(),
    }


async def delete_draft(db: AsyncSession, *, session_token: str) -> None:
    row = await db.scalar(
        select(SignupDraft).where(SignupDraft.session_token == session_token)
    )
    if row is None:
        return
    await db.delete(row)
    await db.commit()


async def require_draft(db: AsyncSession, *, session_token: str) -> dict[str, Any]:
    data = await get_draft(db, session_token=session_token)
    if data is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signup draft not found")
    return data
