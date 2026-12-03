from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user, require
from app.models import Employee, LeaveRequest, LeaveType
from app.modules.leave import service as leave_service
from app.modules.rbac.service import load_grants, office_filter_for_permission

router = APIRouter(prefix="/api/v1/leave", tags=["leave"])


class LeaveTypeIn(BaseModel):
    code: str
    name: str
    is_paid: bool = True
    annual_quota: Decimal | None = None


class LeaveTypeOut(BaseModel):
    id: str
    code: str
    name: str
    is_paid: bool
    is_active: bool


class LeaveRequestIn(BaseModel):
    leave_type_id: str
    from_date: date
    to_date: date
    half_day: bool = False
    reason: str | None = None


class LeaveRequestOut(BaseModel):
    id: str
    employee_id: str
    leave_type_id: str
    from_date: date
    to_date: date
    half_day: bool
    days: str
    status: str
    reason: str | None


class DecideIn(BaseModel):
    note: str | None = None


def _req_out(r: LeaveRequest) -> LeaveRequestOut:
    return LeaveRequestOut(
        id=str(r.id),
        employee_id=str(r.employee_id),
        leave_type_id=str(r.leave_type_id),
        from_date=r.from_date,
        to_date=r.to_date,
        half_day=r.half_day,
        days=str(r.days),
        status=r.status,
        reason=r.reason,
    )


@router.get("/types", response_model=list[LeaveTypeOut])
async def list_types(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[LeaveTypeOut]:
    """Workers list active types to request leave; policy managers see all types."""
    from app.modules.rbac.service import is_super_admin

    grants = await load_grants(db, current.actor)
    can_manage = "leave.manage_policies" in grants
    can_request = "leave.request" in grants or "leave.view" in grants
    if not can_manage and not can_request and not await is_super_admin(db, current.actor):
        raise HTTPException(status_code=403, detail="Forbidden")
    q = select(LeaveType).where(
        LeaveType.organization_id == current.actor.organization_id
    )
    if not can_manage:
        q = q.where(LeaveType.is_active.is_(True))
    rows = (await db.scalars(q)).all()
    return [
        LeaveTypeOut(
            id=str(t.id),
            code=t.code,
            name=t.name,
            is_paid=t.is_paid,
            is_active=t.is_active,
        )
        for t in rows
    ]


list_types.__permission__ = "leave.request"  # type: ignore[attr-defined]


@router.post("/types", response_model=LeaveTypeOut, status_code=201)
async def create_type(
    payload: LeaveTypeIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("leave.manage_policies"))],
) -> LeaveTypeOut:
    t = await leave_service.create_leave_type(
        db,
        organization_id=current.actor.organization_id,
        code=payload.code,
        name=payload.name,
        is_paid=payload.is_paid,
        annual_quota=payload.annual_quota,
        actor_user_id=current.user.id,
    )
    return LeaveTypeOut(
        id=str(t.id), code=t.code, name=t.name, is_paid=t.is_paid, is_active=t.is_active
    )


@router.get("/balances")
async def my_balances(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("leave.view"))],
    year: int | None = None,
    employee_id: str | None = None,
) -> list[dict]:
    y = year or date.today().year
    grants = await load_grants(db, current.actor)
    held = grants.get("leave.view")
    if employee_id:
        if held == "OWN" and current.actor.employee_id != UUID(employee_id):
            raise HTTPException(status_code=403, detail="Forbidden")
        emp = await db.get(Employee, UUID(employee_id))
    else:
        emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Employee not found")
    if held != "OWN" and emp.primary_office_id is not None:
        allowed = await office_filter_for_permission(db, current.actor, "leave.view")
        if allowed is not None and emp.primary_office_id not in allowed:
            raise HTTPException(status_code=403, detail="Forbidden")
    types = (
        await db.scalars(
            select(LeaveType).where(
                LeaveType.organization_id == emp.organization_id,
                LeaveType.is_active.is_(True),
            )
        )
    ).all()
    out = []
    for t in types:
        bal = await leave_service.balance_summary(
            db, employee_id=emp.id, leave_type_id=t.id, year=y
        )
        out.append(
            {
                "leave_type_id": str(t.id),
                "code": t.code,
                "year": y,
                **{k: str(v) for k, v in bal.items()},
            }
        )
    return out


@router.post("/requests", response_model=LeaveRequestOut, status_code=201)
async def create_request(
    payload: LeaveRequestIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("leave.request"))],
) -> LeaveRequestOut:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        raise HTTPException(status_code=400, detail="No employee profile")
    row = await leave_service.create_request(
        db,
        employee=emp,
        leave_type_id=UUID(payload.leave_type_id),
        from_date=payload.from_date,
        to_date=payload.to_date,
        half_day=payload.half_day,
        reason=payload.reason,
        actor_user_id=current.user.id,
    )
    return _req_out(row)


@router.get("/requests", response_model=list[LeaveRequestOut])
async def list_requests(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("leave.view"))],
    status_filter: str | None = None,
) -> list[LeaveRequestOut]:
    q = select(LeaveRequest).where(
        LeaveRequest.organization_id == current.actor.organization_id
    )
    grants = await load_grants(db, current.actor)
    held = grants.get("leave.view")
    if held == "OWN":
        if current.actor.employee_id is None:
            return []
        q = q.where(LeaveRequest.employee_id == current.actor.employee_id)
    else:
        allowed = await office_filter_for_permission(db, current.actor, "leave.view")
        if allowed is not None:
            if not allowed:
                return []
            q = q.join(Employee, Employee.id == LeaveRequest.employee_id).where(
                Employee.primary_office_id.in_(allowed)
            )
    if status_filter:
        q = q.where(LeaveRequest.status == status_filter)
    rows = (await db.scalars(q.order_by(LeaveRequest.created_at.desc()).limit(100))).all()
    return [_req_out(r) for r in rows]


@router.post("/requests/{request_id}/approve", response_model=LeaveRequestOut)
async def approve(
    request_id: UUID,
    payload: DecideIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("leave.approve"))],
) -> LeaveRequestOut:
    row = await db.get(LeaveRequest, request_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await leave_service.decide_request(
        db, row=row, approve=True, actor_user_id=current.user.id, note=payload.note
    )
    return _req_out(row)


@router.post("/requests/{request_id}/reject", response_model=LeaveRequestOut)
async def reject(
    request_id: UUID,
    payload: DecideIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("leave.approve"))],
) -> LeaveRequestOut:
    row = await db.get(LeaveRequest, request_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await leave_service.decide_request(
        db, row=row, approve=False, actor_user_id=current.user.id, note=payload.note
    )
    return _req_out(row)


@router.post("/requests/{request_id}/cancel", response_model=LeaveRequestOut)
async def cancel(
    request_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> LeaveRequestOut:
    row = await db.get(LeaveRequest, request_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None or (
        row.employee_id != emp.id
        and not await _can_approve(db, current)
    ):
        raise HTTPException(status_code=403, detail="Forbidden")
    row = await leave_service.cancel_request(
        db, row=row, actor_user_id=current.user.id
    )
    return _req_out(row)


cancel.__permission__ = "leave.request"  # type: ignore[attr-defined]


async def _can_approve(db: AsyncSession, current: CurrentUser) -> bool:
    from app.modules.rbac.service import ResourceCtx, authorize

    return await authorize(
        db,
        current.actor,
        "leave.approve",
        ResourceCtx(organization_id=current.actor.organization_id),
    )
