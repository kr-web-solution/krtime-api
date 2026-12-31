"""Flexible wage model config on employees."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import Employee
from app.modules.screens import cache as screen_cache

router = APIRouter(prefix="/api/v1/wages", tags=["wages"])

ALLOWED = {"daily", "hourly", "shift", "monthly"}


class WageIn(BaseModel):
    wage_model: str
    wage_rate: Decimal | None = None
    wage_currency: str = Field(default="INR", max_length=8)


@router.get("/employees/{employee_id}")
async def get_wage(
    employee_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary.view"))],
) -> dict[str, Any]:
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    return {
        "employee_id": str(emp.id),
        "wage_model": getattr(emp, "wage_model", "monthly") or "monthly",
        "wage_rate": str(emp.wage_rate) if getattr(emp, "wage_rate", None) is not None else None,
        "wage_currency": getattr(emp, "wage_currency", None) or "INR",
    }


@router.put("/employees/{employee_id}")
async def set_wage(
    employee_id: UUID,
    payload: WageIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary.create"))],
) -> dict[str, Any]:
    if payload.wage_model not in ALLOWED:
        raise HTTPException(status_code=400, detail="Invalid wage_model")
    emp = await db.get(Employee, employee_id)
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    emp.wage_model = payload.wage_model
    emp.wage_rate = payload.wage_rate
    emp.wage_currency = payload.wage_currency
    await db.commit()
    await screen_cache.invalidate(current.actor.organization_id, "people", "payroll")
    return {
        "employee_id": str(emp.id),
        "wage_model": emp.wage_model,
        "wage_rate": str(emp.wage_rate) if emp.wage_rate is not None else None,
        "wage_currency": emp.wage_currency,
    }


def compute_flexible_earning(
    *,
    wage_model: str,
    wage_rate: Decimal | None,
    present_days: Decimal,
    hours_worked: Decimal,
    shifts_worked: Decimal,
) -> Decimal:
    """Pure helper for payroll engine integration."""
    rate = wage_rate or Decimal("0")
    if wage_model == "daily":
        return (rate * present_days).quantize(Decimal("0.01"))
    if wage_model == "hourly":
        return (rate * hours_worked).quantize(Decimal("0.01"))
    if wage_model == "shift":
        return (rate * shifts_worked).quantize(Decimal("0.01"))
    return Decimal("0.00")
