from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import PlainTextResponse

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import Employee, PayrollPeriod, PayrollRun, PayrollRunEmployee
from app.modules.payroll import service as payroll_service

router = APIRouter(prefix="/api/v1/payroll", tags=["payroll"])


class PeriodIn(BaseModel):
    year: int
    month: int = Field(ge=1, le=12)
    office_id: str | None = None


class PeriodOut(BaseModel):
    id: str
    year: int
    month: int
    status: str
    locked: bool
    start_date: str
    end_date: str


class RunIn(BaseModel):
    period_id: str
    dry_run: bool = False


class RunOut(BaseModel):
    id: str
    period_id: str
    run_no: int
    status: str
    dry_run: bool
    totals: dict
    prepared_by: str | None
    approved_by: str | None


class TransitionIn(BaseModel):
    note: str | None = None


def _period_out(p: PayrollPeriod) -> PeriodOut:
    return PeriodOut(
        id=str(p.id),
        year=p.year,
        month=p.month,
        status=p.status,
        locked=p.locked,
        start_date=p.start_date.isoformat(),
        end_date=p.end_date.isoformat(),
    )


def _run_out(r: PayrollRun) -> RunOut:
    return RunOut(
        id=str(r.id),
        period_id=str(r.period_id),
        run_no=r.run_no,
        status=r.status,
        dry_run=r.dry_run,
        totals=r.totals or {},
        prepared_by=str(r.prepared_by) if r.prepared_by else None,
        approved_by=str(r.approved_by) if r.approved_by else None,
    )


@router.post("/periods", response_model=PeriodOut, status_code=201)
async def create_period(
    payload: PeriodIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.prepare"))],
) -> PeriodOut:
    p = await payroll_service.create_period(
        db,
        organization_id=current.actor.organization_id,
        year=payload.year,
        month=payload.month,
        office_id=UUID(payload.office_id) if payload.office_id else None,
        actor_user_id=current.user.id,
    )
    return _period_out(p)


@router.get("/periods", response_model=list[PeriodOut])
async def list_periods(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.prepare"))],
) -> list[PeriodOut]:
    rows = (
        await db.scalars(
            select(PayrollPeriod)
            .where(PayrollPeriod.organization_id == current.actor.organization_id)
            .order_by(PayrollPeriod.year.desc(), PayrollPeriod.month.desc())
        )
    ).all()
    return [_period_out(p) for p in rows]


@router.post("/runs", response_model=RunOut, status_code=201)
async def create_run(
    payload: RunIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.prepare"))],
) -> RunOut:
    period = await db.get(PayrollPeriod, UUID(payload.period_id))
    if period is None or period.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Period not found")
    run = await payroll_service.create_run(
        db, period=period, dry_run=payload.dry_run, actor_user_id=current.user.id
    )
    return _run_out(run)


@router.get("/runs", response_model=list[RunOut])
async def list_runs(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.prepare"))],
    period_id: str | None = None,
) -> list[RunOut]:
    q = select(PayrollRun).where(
        PayrollRun.organization_id == current.actor.organization_id
    )
    if period_id:
        q = q.where(PayrollRun.period_id == UUID(period_id))
    rows = (await db.scalars(q.order_by(PayrollRun.created_at.desc()))).all()
    return [_run_out(r) for r in rows]


@router.get("/runs/{run_id}", response_model=RunOut)
async def get_run(
    run_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.prepare"))],
) -> RunOut:
    run = await db.get(PayrollRun, run_id)
    if run is None or run.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    return _run_out(run)


@router.post("/runs/{run_id}/calculate", response_model=RunOut)
async def calculate(
    run_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.calculate"))],
) -> RunOut:
    run = await db.get(PayrollRun, run_id)
    if run is None or run.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    run = await payroll_service.calculate_run(
        db, run=run, actor_user_id=current.user.id
    )
    return _run_out(run)


@router.get("/runs/{run_id}/employees")
async def run_employees(
    run_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.review"))],
) -> list[dict[str, Any]]:
    run = await db.get(PayrollRun, run_id)
    if run is None or run.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    rows = (
        await db.scalars(
            select(PayrollRunEmployee).where(PayrollRunEmployee.run_id == run_id)
        )
    ).all()
    return [
        {
            "id": str(r.id),
            "employee_id": str(r.employee_id),
            "gross": str(r.gross),
            "deductions": str(r.total_deductions),
            "net": str(r.net),
            "paid_days": str(r.paid_days),
            "status": r.status,
            "exceptions": r.exceptions,
        }
        for r in rows
    ]


async def _transition(
    run_id: UUID,
    action: str,
    payload: TransitionIn,
    db: AsyncSession,
    current: CurrentUser,
) -> RunOut:
    run = await db.get(PayrollRun, run_id)
    if run is None or run.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    run = await payroll_service.transition_run(
        db,
        run=run,
        action=action,
        actor_user_id=current.user.id,
        note=payload.note,
    )
    return _run_out(run)


@router.post("/runs/{run_id}/submit-review", response_model=RunOut)
async def submit_review(
    run_id: UUID,
    payload: TransitionIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.review"))],
) -> RunOut:
    return await _transition(run_id, "submit_review", payload, db, current)


@router.post("/runs/{run_id}/approve", response_model=RunOut)
async def approve(
    run_id: UUID,
    payload: TransitionIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.approve"))],
) -> RunOut:
    return await _transition(run_id, "approve", payload, db, current)


@router.post("/runs/{run_id}/reject", response_model=RunOut)
async def reject(
    run_id: UUID,
    payload: TransitionIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.approve"))],
) -> RunOut:
    return await _transition(run_id, "reject", payload, db, current)


@router.post("/runs/{run_id}/finalize", response_model=RunOut)
async def finalize(
    run_id: UUID,
    payload: TransitionIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.finalize"))],
) -> RunOut:
    return await _transition(run_id, "finalize", payload, db, current)


@router.post("/runs/{run_id}/mark-paid", response_model=RunOut)
async def mark_paid(
    run_id: UUID,
    payload: TransitionIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.mark_paid"))],
) -> RunOut:
    return await _transition(run_id, "mark_paid", payload, db, current)


@router.get("/runs/{run_id}/bank-export")
async def bank_export(
    run_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payroll.mark_paid"))],
) -> Response:
    run = await db.get(PayrollRun, run_id)
    if run is None or run.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    if run.status not in {"FINALIZED", "PAID"}:
        raise HTTPException(status_code=400, detail="Run not finalized")
    rows = (
        await db.scalars(
            select(PayrollRunEmployee).where(PayrollRunEmployee.run_id == run_id)
        )
    ).all()
    emp_ids = [r.employee_id for r in rows]
    emps: dict = {}
    if emp_ids:
        emps = {
            e.id: e
            for e in (await db.scalars(select(Employee).where(Employee.id.in_(emp_ids)))).all()
        }
    csv = payroll_service.bank_export_csv(list(rows), emps)
    return PlainTextResponse(csv, media_type="text/csv")
