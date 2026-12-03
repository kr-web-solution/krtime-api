from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, require
from app.models import Employee
from app.models.payslip import Payslip, PayslipBulkJob, PayslipVersion
from app.modules.payslips import service as payslip_service
from app.modules.rbac.service import ResourceCtx, authorize

router = APIRouter(prefix="/api/v1/payslips", tags=["payslips"])


class GenerateIn(BaseModel):
    run_employee_id: str
    locale: str = "en"


class BulkIn(BaseModel):
    run_id: str
    locale: str = "en"


class ReissueIn(BaseModel):
    reason: str = Field(min_length=3)
    locale: str = "en"


class PayslipOut(BaseModel):
    id: str
    payslip_no: str
    employee_id: str
    run_id: str
    current_version: int
    status: str
    locale: str
    period_label: str | None = None
    net: str | None = None


def _out(p: Payslip, version: PayslipVersion | None = None) -> PayslipOut:
    snap = version.snapshot if version else {}
    return PayslipOut(
        id=str(p.id),
        payslip_no=p.payslip_no,
        employee_id=str(p.employee_id),
        run_id=str(p.run_id),
        current_version=p.current_version,
        status=p.status,
        locale=p.locale,
        period_label=snap.get("period_label"),
        net=snap.get("net"),
    )


async def _can_generate(db: AsyncSession, current: CurrentUser) -> bool:
    return await authorize(
        db,
        current.actor,
        "payslips.generate",
        ResourceCtx(organization_id=current.actor.organization_id),
    )


@router.get("", response_model=list[PayslipOut])
async def list_payslips(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.view"))],
    employee_id: str | None = None,
    run_id: str | None = None,
) -> list[PayslipOut]:
    q = select(Payslip).where(Payslip.organization_id == current.actor.organization_id)
    if employee_id:
        q = q.where(Payslip.employee_id == UUID(employee_id))
    elif run_id:
        q = q.where(Payslip.run_id == UUID(run_id))
    elif not await _can_generate(db, current):
        emp = await db.scalar(
            select(Employee).where(Employee.user_id == current.user.id)
        )
        if emp is None:
            return []
        q = q.where(Payslip.employee_id == emp.id)
    if run_id and employee_id:
        q = q.where(Payslip.run_id == UUID(run_id))
    rows = (await db.scalars(q.order_by(Payslip.created_at.desc()).limit(100))).all()
    out: list[PayslipOut] = []
    for p in rows:
        ver = await db.scalar(
            select(PayslipVersion).where(
                PayslipVersion.payslip_id == p.id,
                PayslipVersion.version == p.current_version,
            )
        )
        out.append(_out(p, ver))
    return out


@router.get("/me", response_model=list[PayslipOut])
async def my_payslips(
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.view"))],
) -> list[PayslipOut]:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    if emp is None:
        return []
    rows = (
        await db.scalars(
            select(Payslip)
            .where(
                Payslip.organization_id == current.actor.organization_id,
                Payslip.employee_id == emp.id,
            )
            .order_by(Payslip.created_at.desc())
            .limit(50)
        )
    ).all()
    out: list[PayslipOut] = []
    for p in rows:
        ver = await db.scalar(
            select(PayslipVersion).where(
                PayslipVersion.payslip_id == p.id,
                PayslipVersion.version == p.current_version,
            )
        )
        out.append(_out(p, ver))
    return out


@router.get("/verify/{payslip_no}")
async def verify(
    payslip_no: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    code: Annotated[str, Query(min_length=4)],
) -> dict[str, Any]:
    return await payslip_service.verify_public(db, payslip_no=payslip_no, code=code)


verify.__permission__ = "public"  # type: ignore[attr-defined]


@router.post("/generate", status_code=201)
async def generate(
    payload: GenerateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.generate"))],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Idempotency-Key required")
    payslip, version, code = await payslip_service.generate_for_run_employee(
        db,
        run_employee_id=UUID(payload.run_employee_id),
        actor_user_id=current.user.id,
        organization_id=current.actor.organization_id,
        locale=payload.locale,
    )
    return {
        "id": str(payslip.id),
        "payslip_no": payslip.payslip_no,
        "version": version.version,
        "sha256": version.sha256,
        "verification_code": code,
    }


@router.post("/bulk", status_code=202)
async def bulk(
    payload: BulkIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.generate"))],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Idempotency-Key required")
    job = await payslip_service.bulk_generate(
        db,
        run_id=UUID(payload.run_id),
        actor_user_id=current.user.id,
        organization_id=current.actor.organization_id,
        locale=payload.locale,
    )
    return {
        "job_id": str(job.id),
        "status": job.status,
        "total": job.total,
        "done": job.done,
        "failed": job.failed,
        "percent": int(100 * job.done / job.total) if job.total else 100,
    }


@router.get("/bulk/{job_id}")
async def bulk_status(
    job_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.generate"))],
) -> dict[str, Any]:
    job = await db.get(PayslipBulkJob, job_id)
    if job is None or job.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": str(job.id),
        "status": job.status,
        "total": job.total,
        "done": job.done,
        "failed": job.failed,
        "percent": int(100 * job.done / job.total) if job.total else 100,
        "errors": job.errors,
    }


@router.get("/{payslip_id}", response_model=PayslipOut)
async def get_payslip(
    payslip_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.view"))],
) -> PayslipOut:
    p = await db.get(Payslip, payslip_id)
    if p is None or p.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    if not await _can_generate(db, current):
        emp = await db.scalar(
            select(Employee).where(Employee.user_id == current.user.id)
        )
        if emp is None or p.employee_id != emp.id:
            raise HTTPException(status_code=403, detail="Not your payslip")
    ver = await db.scalar(
        select(PayslipVersion).where(
            PayslipVersion.payslip_id == p.id,
            PayslipVersion.version == p.current_version,
        )
    )
    return _out(p, ver)


@router.get("/{payslip_id}/download")
async def download(
    payslip_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.download"))],
) -> Response:
    emp = await db.scalar(select(Employee).where(Employee.user_id == current.user.id))
    own_only = not await _can_generate(db, current)
    data, payslip_no, _p = await payslip_service.get_pdf_bytes(
        db,
        payslip_id=payslip_id,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
        employee_id=emp.id if emp else None,
        own_only=own_only,
    )
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{payslip_no}.pdf"'},
    )


@router.post("/{payslip_id}/reissue")
async def reissue(
    payslip_id: UUID,
    payload: ReissueIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.reissue"))],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Idempotency-Key required")
    p = await db.get(Payslip, payslip_id)
    if p is None or p.organization_id != current.actor.organization_id:
        raise HTTPException(status_code=404, detail="Not found")
    payslip, version, code = await payslip_service.generate_for_run_employee(
        db,
        run_employee_id=p.run_employee_id,
        actor_user_id=current.user.id,
        organization_id=current.actor.organization_id,
        locale=payload.locale,
        reason=payload.reason,
        reissue=True,
    )
    return {
        "id": str(payslip.id),
        "payslip_no": payslip.payslip_no,
        "version": version.version,
        "sha256": version.sha256,
        "verification_code": code,
    }


@router.post("/{payslip_id}/email")
async def email_payslip(
    payslip_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require("payslips.generate"))],
) -> dict[str, Any]:
    return await payslip_service.queue_email(
        db,
        payslip_id=payslip_id,
        organization_id=current.actor.organization_id,
        actor_user_id=current.user.id,
    )
