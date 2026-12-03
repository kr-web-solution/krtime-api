from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import (
    Employee,
    EmployeeSalaryRevision,
    SalaryComponent,
    StatutoryRule,
)
from app.modules.salary import service as salary_service

router = APIRouter(prefix="/api/v1/salary", tags=["salary"])


class ComponentIn(BaseModel):
    code: str
    name: str
    kind: str = Field(pattern="^(EARNING|DEDUCTION|EMPLOYER_CONTRIBUTION)$")
    calc_type: str = Field(pattern="^(FIXED|PERCENT_OF|ATTENDANCE_RATE|MANUAL)$")
    base_component_id: str | None = None
    percent: Decimal | None = None
    default_amount: Decimal | None = None
    prorate: bool = True
    sort_order: int = 100


class ComponentOut(BaseModel):
    id: str
    code: str
    name: str
    kind: str
    calc_type: str
    is_active: bool


class RevisionItemIn(BaseModel):
    component_id: str
    amount: Decimal | None = None
    percent: Decimal | None = None


class RevisionIn(BaseModel):
    employee_id: str
    effective_from: date
    reason: str | None = None
    template_id: str | None = None
    items: list[RevisionItemIn]


class RevisionOut(BaseModel):
    id: str
    employee_id: str
    effective_from: date
    status: str
    created_by: str | None
    approved_by: str | None


class TemplateIn(BaseModel):
    name: str
    items: list[dict[str, Any]] = Field(default_factory=list)


class StatutoryIn(BaseModel):
    rule_type: str
    effective_from: date
    parameters: dict[str, Any] = Field(default_factory=dict)


@router.get("/components", response_model=list[ComponentOut])
async def list_components(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary_components.manage"))],
) -> list[ComponentOut]:
    rows = (
        await db.scalars(
            select(SalaryComponent).where(
                SalaryComponent.organization_id == current.actor.organization_id
            )
        )
    ).all()
    return [
        ComponentOut(
            id=str(c.id),
            code=c.code,
            name=c.name,
            kind=c.kind,
            calc_type=c.calc_type,
            is_active=c.is_active,
        )
        for c in rows
    ]


@router.post("/components", response_model=ComponentOut, status_code=201)
async def create_component(
    payload: ComponentIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary_components.manage"))],
) -> ComponentOut:
    c = await salary_service.create_component(
        db,
        organization_id=current.actor.organization_id,
        code=payload.code,
        name=payload.name,
        kind=payload.kind,
        calc_type=payload.calc_type,
        actor_user_id=current.user.id,
        base_component_id=(
            UUID(payload.base_component_id) if payload.base_component_id else None
        ),
        percent=payload.percent,
        default_amount=payload.default_amount,
        prorate=payload.prorate,
        sort_order=payload.sort_order,
    )
    return ComponentOut(
        id=str(c.id),
        code=c.code,
        name=c.name,
        kind=c.kind,
        calc_type=c.calc_type,
        is_active=c.is_active,
    )


@router.post("/templates", status_code=201)
async def create_template(
    payload: TemplateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary_components.manage"))],
) -> dict[str, str]:
    t = await salary_service.create_template(
        db,
        organization_id=current.actor.organization_id,
        name=payload.name,
        items=payload.items,
    )
    return {"id": str(t.id), "name": t.name}


@router.post("/revisions", response_model=RevisionOut, status_code=201)
async def create_revision(
    payload: RevisionIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary.create"))],
) -> RevisionOut:
    emp = await db.get(Employee, UUID(payload.employee_id))
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Employee not found")
    row = await salary_service.create_revision(
        db,
        employee_id=emp.id,
        organization_id=emp.organization_id,
        effective_from=payload.effective_from,
        items=[i.model_dump() for i in payload.items],
        actor_user_id=current.user.id,
        reason=payload.reason,
        template_id=UUID(payload.template_id) if payload.template_id else None,
    )
    return RevisionOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        effective_from=row.effective_from,
        status=row.status,
        created_by=str(row.created_by) if row.created_by else None,
        approved_by=str(row.approved_by) if row.approved_by else None,
    )


@router.post("/revisions/{revision_id}/submit", response_model=RevisionOut)
async def submit_revision(
    revision_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary.create"))],
) -> RevisionOut:
    row = await db.get(EmployeeSalaryRevision, revision_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await salary_service.submit_revision(
        db, revision=row, actor_user_id=current.user.id
    )
    return RevisionOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        effective_from=row.effective_from,
        status=row.status,
        created_by=str(row.created_by) if row.created_by else None,
        approved_by=str(row.approved_by) if row.approved_by else None,
    )


@router.post("/revisions/{revision_id}/approve", response_model=RevisionOut)
async def approve_revision(
    revision_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary.approve"))],
) -> RevisionOut:
    row = await db.get(EmployeeSalaryRevision, revision_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await salary_service.approve_revision(
        db, revision=row, actor_user_id=current.user.id
    )
    return RevisionOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        effective_from=row.effective_from,
        status=row.status,
        created_by=str(row.created_by) if row.created_by else None,
        approved_by=str(row.approved_by) if row.approved_by else None,
    )


@router.post("/revisions/{revision_id}/reject", response_model=RevisionOut)
async def reject_revision(
    revision_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary.approve"))],
) -> RevisionOut:
    row = await db.get(EmployeeSalaryRevision, revision_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row = await salary_service.reject_revision(
        db, revision=row, actor_user_id=current.user.id
    )
    return RevisionOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        effective_from=row.effective_from,
        status=row.status,
        created_by=str(row.created_by) if row.created_by else None,
        approved_by=str(row.approved_by) if row.approved_by else None,
    )


@router.get("/revisions", response_model=list[RevisionOut])
async def list_revisions(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("salary.view"))],
    employee_id: str | None = None,
) -> list[RevisionOut]:
    q = select(EmployeeSalaryRevision).where(
        EmployeeSalaryRevision.organization_id == current.actor.organization_id
    )
    if employee_id:
        q = q.where(EmployeeSalaryRevision.employee_id == UUID(employee_id))
    rows = (await db.scalars(q.order_by(EmployeeSalaryRevision.effective_from.desc()))).all()
    return [
        RevisionOut(
            id=str(r.id),
            employee_id=str(r.employee_id),
            effective_from=r.effective_from,
            status=r.status,
            created_by=str(r.created_by) if r.created_by else None,
            approved_by=str(r.approved_by) if r.approved_by else None,
        )
        for r in rows
    ]


@router.post("/statutory-rules", status_code=201)
async def create_statutory(
    payload: StatutoryIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("statutory.manage"))],
) -> dict[str, Any]:
    row = StatutoryRule(
        organization_id=current.actor.organization_id,
        rule_type=payload.rule_type,
        effective_from=payload.effective_from,
        parameters=payload.parameters,
        is_enabled=False,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {
        "id": str(row.id),
        "rule_type": row.rule_type,
        "is_enabled": False,
        "banner": "Not validated — do not use for real payroll",
    }


@router.post("/statutory-rules/{rule_id}/validate")
async def validate_statutory(
    rule_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("statutory.manage"))],
) -> dict[str, Any]:
    from datetime import UTC, datetime

    row = await db.get(StatutoryRule, rule_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row.validated_by = current.user.id
    row.validated_at = datetime.now(UTC)
    row.is_enabled = True
    await db.commit()
    return {"id": str(row.id), "is_enabled": True, "validated": True}
