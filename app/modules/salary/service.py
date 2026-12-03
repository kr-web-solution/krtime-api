"""Salary components, templates, revisions (maker-checker)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    EmployeeSalaryItem,
    EmployeeSalaryRevision,
    SalaryComponent,
    SalaryTemplate,
    SalaryTemplateItem,
)
from app.modules.audit.service import write_audit


async def create_component(
    db: AsyncSession,
    *,
    organization_id: UUID,
    code: str,
    name: str,
    kind: str,
    calc_type: str,
    actor_user_id: UUID,
    base_component_id: UUID | None = None,
    percent: Decimal | None = None,
    default_amount: Decimal | None = None,
    prorate: bool = True,
    sort_order: int = 100,
) -> SalaryComponent:
    row = SalaryComponent(
        organization_id=organization_id,
        code=code.upper(),
        name=name,
        kind=kind,
        calc_type=calc_type,
        base_component_id=base_component_id,
        percent=percent,
        default_amount=default_amount,
        prorate=prorate,
        sort_order=sort_order,
    )
    db.add(row)
    await db.flush()
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="salary.component_create",
        entity_type="salary_component",
        entity_id=str(row.id),
        after={"code": code},
    )
    await db.commit()
    await db.refresh(row)
    return row


async def create_revision(
    db: AsyncSession,
    *,
    employee_id: UUID,
    organization_id: UUID,
    effective_from: date,
    items: list[dict],
    actor_user_id: UUID,
    reason: str | None = None,
    template_id: UUID | None = None,
) -> EmployeeSalaryRevision:
    row = EmployeeSalaryRevision(
        employee_id=employee_id,
        organization_id=organization_id,
        effective_from=effective_from,
        template_id=template_id,
        status="DRAFT",
        created_by=actor_user_id,
        reason=reason,
    )
    db.add(row)
    await db.flush()
    for it in items:
        db.add(
            EmployeeSalaryItem(
                revision_id=row.id,
                component_id=UUID(str(it["component_id"])),
                amount=Decimal(str(it["amount"])) if it.get("amount") is not None else None,
                percent=Decimal(str(it["percent"])) if it.get("percent") is not None else None,
            )
        )
    await db.commit()
    await db.refresh(row)
    return row


async def submit_revision(
    db: AsyncSession, *, revision: EmployeeSalaryRevision, actor_user_id: UUID
) -> EmployeeSalaryRevision:
    if revision.status != "DRAFT":
        raise HTTPException(status_code=400, detail="Only DRAFT can be submitted")
    revision.status = "PENDING_APPROVAL"
    await write_audit(
        db,
        organization_id=revision.organization_id,
        actor_user_id=actor_user_id,
        action="salary.submit",
        entity_type="salary_revision",
        entity_id=str(revision.id),
    )
    await db.commit()
    await db.refresh(revision)
    return revision


async def approve_revision(
    db: AsyncSession, *, revision: EmployeeSalaryRevision, actor_user_id: UUID
) -> EmployeeSalaryRevision:
    if revision.status != "PENDING_APPROVAL":
        raise HTTPException(status_code=400, detail="Not pending approval")
    if revision.created_by == actor_user_id:
        raise HTTPException(
            status_code=403, detail="Creator cannot approve (separation of duties)"
        )
    # close previous approved overlapping
    prev = (
        await db.scalars(
            select(EmployeeSalaryRevision).where(
                EmployeeSalaryRevision.employee_id == revision.employee_id,
                EmployeeSalaryRevision.status == "APPROVED",
                EmployeeSalaryRevision.effective_to.is_(None),
                EmployeeSalaryRevision.id != revision.id,
            )
        )
    ).all()
    for p in prev:
        if p.effective_from < revision.effective_from:
            from datetime import timedelta

            p.effective_to = revision.effective_from - timedelta(days=1)
    revision.status = "APPROVED"
    revision.approved_by = actor_user_id
    await write_audit(
        db,
        organization_id=revision.organization_id,
        actor_user_id=actor_user_id,
        action="salary.approve",
        entity_type="salary_revision",
        entity_id=str(revision.id),
    )
    await db.commit()
    await db.refresh(revision)
    return revision


async def reject_revision(
    db: AsyncSession, *, revision: EmployeeSalaryRevision, actor_user_id: UUID
) -> EmployeeSalaryRevision:
    if revision.status != "PENDING_APPROVAL":
        raise HTTPException(status_code=400, detail="Not pending approval")
    if revision.created_by == actor_user_id:
        raise HTTPException(status_code=403, detail="Creator cannot reject own revision")
    revision.status = "REJECTED"
    revision.approved_by = actor_user_id
    await db.commit()
    await db.refresh(revision)
    return revision


async def create_template(
    db: AsyncSession,
    *,
    organization_id: UUID,
    name: str,
    items: list[dict],
) -> SalaryTemplate:
    t = SalaryTemplate(organization_id=organization_id, name=name)
    db.add(t)
    await db.flush()
    for it in items:
        db.add(
            SalaryTemplateItem(
                template_id=t.id,
                component_id=UUID(str(it["component_id"])),
                default_amount=(
                    Decimal(str(it["default_amount"]))
                    if it.get("default_amount") is not None
                    else None
                ),
                default_percent=(
                    Decimal(str(it["default_percent"]))
                    if it.get("default_percent") is not None
                    else None
                ),
            )
        )
    await db.commit()
    await db.refresh(t)
    return t
