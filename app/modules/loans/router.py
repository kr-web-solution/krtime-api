from __future__ import annotations

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import Employee, EmployeeLoan, LoanRepayment, Reimbursement
from app.modules.audit.service import write_audit

router = APIRouter(prefix="/api/v1/loans", tags=["loans"])
reimb_router = APIRouter(prefix="/api/v1/reimbursements", tags=["reimbursements"])


class LoanIn(BaseModel):
    employee_id: str
    kind: str = Field(pattern="^(LOAN|ADVANCE)$")
    principal: Decimal
    installments: int = Field(ge=1, le=120)
    start_period_year: int
    start_period_month: int = Field(ge=1, le=12)


class LoanOut(BaseModel):
    id: str
    employee_id: str
    kind: str
    principal: str
    emi: str
    installments: int
    status: str


@router.post("", response_model=LoanOut, status_code=201)
async def create_loan(
    payload: LoanIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("loans.manage"))],
) -> LoanOut:
    emp = await db.get(Employee, UUID(payload.employee_id))
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Employee not found")
    emi = (payload.principal / Decimal(payload.installments)).quantize(Decimal("0.01"))
    row = EmployeeLoan(
        employee_id=emp.id,
        organization_id=emp.organization_id,
        kind=payload.kind,
        principal=payload.principal,
        installments=payload.installments,
        emi=emi,
        start_period_year=payload.start_period_year,
        start_period_month=payload.start_period_month,
        status="PENDING",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return LoanOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        kind=row.kind,
        principal=str(row.principal),
        emi=str(row.emi),
        installments=row.installments,
        status=row.status,
    )


@router.post("/{loan_id}/approve", response_model=LoanOut)
async def approve_loan(
    loan_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("loans.manage"))],
) -> LoanOut:
    row = await db.get(EmployeeLoan, loan_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row.status = "ACTIVE"
    row.approved_by = current.user.id
    await write_audit(
        db,
        organization_id=row.organization_id,
        actor_user_id=current.user.id,
        action="loans.approve",
        entity_type="employee_loan",
        entity_id=str(row.id),
    )
    await db.commit()
    await db.refresh(row)
    return LoanOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        kind=row.kind,
        principal=str(row.principal),
        emi=str(row.emi),
        installments=row.installments,
        status=row.status,
    )


@router.get("", response_model=list[LoanOut])
async def list_loans(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("loans.manage"))],
) -> list[LoanOut]:
    rows = (
        await db.scalars(
            select(EmployeeLoan).where(
                EmployeeLoan.organization_id == current.actor.organization_id
            )
        )
    ).all()
    return [
        LoanOut(
            id=str(r.id),
            employee_id=str(r.employee_id),
            kind=r.kind,
            principal=str(r.principal),
            emi=str(r.emi),
            installments=r.installments,
            status=r.status,
        )
        for r in rows
    ]


@router.get("/{loan_id}/balance")
async def loan_balance(
    loan_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("loans.manage"))],
) -> dict[str, str]:
    row = await db.get(EmployeeLoan, loan_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    repaid = (
        await db.scalars(
            select(LoanRepayment).where(
                LoanRepayment.loan_id == loan_id,
                LoanRepayment.status == "DEDUCTED",
            )
        )
    ).all()
    paid = sum((r.amount for r in repaid), Decimal("0"))
    balance = row.principal - paid
    return {
        "principal": str(row.principal),
        "repaid": str(paid),
        "balance": str(balance.quantize(Decimal("0.01"))),
    }


class ReimbIn(BaseModel):
    category: str
    amount: Decimal
    bill_path: str | None = None
    employee_id: str | None = None


class ReimbOut(BaseModel):
    id: str
    employee_id: str
    category: str
    amount: str
    status: str


@reimb_router.post("", response_model=ReimbOut, status_code=201)
async def create_reimb(
    payload: ReimbIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("reimbursements.request"))],
) -> ReimbOut:
    if payload.employee_id:
        emp = await db.get(Employee, UUID(payload.employee_id))
    else:
        emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None or emp.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Employee not found")
    row = Reimbursement(
        employee_id=emp.id,
        organization_id=emp.organization_id,
        category=payload.category,
        amount=payload.amount,
        bill_path=payload.bill_path,
        status="PENDING",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return ReimbOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        category=row.category,
        amount=str(row.amount),
        status=row.status,
    )


@reimb_router.post("/{reimb_id}/approve", response_model=ReimbOut)
async def approve_reimb(
    reimb_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("reimbursements.approve"))],
) -> ReimbOut:
    row = await db.get(Reimbursement, reimb_id)
    if row is None or row.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    row.status = "APPROVED"
    row.approver_id = current.user.id
    await db.commit()
    await db.refresh(row)
    return ReimbOut(
        id=str(row.id),
        employee_id=str(row.employee_id),
        category=row.category,
        amount=str(row.amount),
        status=row.status,
    )


@reimb_router.get("", response_model=list[ReimbOut])
async def list_reimb(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("reimbursements.approve"))],
) -> list[ReimbOut]:
    rows = (
        await db.scalars(
            select(Reimbursement).where(
                Reimbursement.organization_id == current.actor.organization_id
            )
        )
    ).all()
    return [
        ReimbOut(
            id=str(r.id),
            employee_id=str(r.employee_id),
            category=r.category,
            amount=str(r.amount),
            status=r.status,
        )
        for r in rows
    ]
