"""Row-level security helper — SET LOCAL app.org_id per transaction."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def set_org_context(session: AsyncSession, organization_id: UUID | None) -> None:
    if organization_id is None:
        await session.execute(text("SELECT set_config('app.org_id', '', true)"))
        return
    await session.execute(
        text("SELECT set_config('app.org_id', :oid, true)"),
        {"oid": str(organization_id)},
    )
