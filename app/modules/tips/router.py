"""Tip pools and lines — feed into payroll as earnings later."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import Employee, Office
from app.models.workforce import TipLine, TipPool

router = APIRouter(prefix="/api/v1/tips", tags=["tips"])


class PoolIn(BaseModel):
    office_id: UUID
    work_date: date
    total_amount: Decimal = Field(default=Decimal("0"))


class LineIn(BaseModel):
    employee_id: UUID
    amount: Decimal
    note: str | None = None


class DistributeIn(BaseModel):
    lines: list[LineIn]


@router.post("/pools")
async def create_pool(
    payload: PoolIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.adjust"))],
) -> dict[str, Any]:
    org_id = current.actor.organization_id
    office = await db.get(Office, payload.office_id)
    if office is None or office.organization_id != org_id or office.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Office not found in organization")
    now = datetime.now(UTC)
    pool = TipPool(
        id=uuid4(),
        organization_id=org_id,
        office_id=payload.office_id,
        work_date=payload.work_date,
        total_amount=payload.total_amount,
        status="OPEN",
        created_at=now,
        updated_at=now,
    )
    db.add(pool)
    await db.commit()
    return {
        "id": str(pool.id),
        "work_date": pool.work_date.isoformat(),
        "total_amount": str(pool.total_amount),
        "status": pool.status,
    }


@router.get("/pools")
async def list_pools(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.review"))],
    office_id: Annotated[UUID | None, Query()] = None,
    work_date: Annotated[date | None, Query()] = None,
) -> list[dict[str, Any]]:
    q = select(TipPool).where(TipPool.organization_id == current.actor.organization_id)
    if office_id:
        q = q.where(TipPool.office_id == office_id)
    if work_date:
        q = q.where(TipPool.work_date == work_date)
    rows = await db.scalars(q.order_by(TipPool.work_date.desc()).limit(50))
    return [
        {
            "id": str(p.id),
            "office_id": str(p.office_id),
            "work_date": p.work_date.isoformat(),
            "total_amount": str(p.total_amount),
            "status": p.status,
        }
        for p in rows
    ]


@router.post("/pools/{pool_id}/distribute")
async def distribute(
    pool_id: UUID,
    payload: DistributeIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.adjust"))],
) -> dict[str, Any]:
    pool = await db.get(TipPool, pool_id)
    if pool is None or pool.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Pool not found")
    if pool.status != "OPEN":
        raise HTTPException(status_code=400, detail="Pool already distributed")
    now = datetime.now(UTC)
    total = Decimal("0")
    for line in payload.lines:
        emp = await db.get(Employee, line.employee_id)
        if emp is None or emp.organization_id != current.actor.organization_id or emp.deleted_at is not None:
            raise HTTPException(status_code=404, detail=f"Employee {line.employee_id} not found in organization")
        total += Decimal(line.amount)
        db.add(
            TipLine(
                id=uuid4(),
                tip_pool_id=pool.id,
                employee_id=line.employee_id,
                amount=line.amount,
                note=line.note,
                created_at=now,
                updated_at=now,
            )
        )
    pool.total_amount = total
    pool.status = "DISTRIBUTED"
    pool.updated_at = now
    await db.commit()
    return {
        "id": str(pool.id),
        "status": pool.status,
        "total_amount": str(pool.total_amount),
        "line_count": len(payload.lines),
    }


@router.get("/employee/{employee_id}")
async def employee_tips(
    employee_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.review"))],
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> dict[str, Any]:
    q = (
        select(TipLine, TipPool)
        .join(TipPool, TipPool.id == TipLine.tip_pool_id)
        .where(
            TipLine.employee_id == employee_id,
            TipPool.organization_id == current.actor.organization_id,
        )
    )
    if date_from:
        q = q.where(TipPool.work_date >= date_from)
    if date_to:
        q = q.where(TipPool.work_date <= date_to)
    rows = (await db.execute(q.limit(200))).all()
    lines = [
        {
            "id": str(line.id),
            "amount": str(line.amount),
            "work_date": pool.work_date.isoformat(),
            "note": line.note,
        }
        for line, pool in rows
    ]
    total = sum((Decimal(x["amount"]) for x in lines), Decimal("0"))
    return {"employee_id": str(employee_id), "total": str(total), "lines": lines}
