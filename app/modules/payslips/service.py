"""Payslip generation, reissue, verify, bulk jobs."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import (
    Employee,
    Office,
    Organization,
    PayrollLine,
    PayrollPeriod,
    PayrollRun,
    PayrollRunEmployee,
)
from app.models.payslip import Payslip, PayslipBulkJob, PayslipVersion
from app.modules.audit.service import write_audit
from app.modules.payslips.amount_words import amount_in_words_inr
from app.modules.payslips.pdf import render_pdf

_MONTHS = (
    "",
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _money(v: Decimal | int | str) -> str:
    return f"{Decimal(v):.2f}"


async def _build_snapshot(
    db: AsyncSession,
    *,
    re: PayrollRunEmployee,
    period: PayrollPeriod,
    org: Organization,
    emp: Employee,
    payslip_no: str,
) -> dict[str, Any]:
    lines = (
        await db.scalars(
            select(PayrollLine).where(PayrollLine.run_employee_id == re.id)
        )
    ).all()
    earnings: list[dict[str, str]] = []
    deductions: list[dict[str, str]] = []
    employer: list[dict[str, str]] = []
    for ln in lines:
        snap = ln.component_snapshot or {}
        row = {
            "name": str(snap.get("name") or snap.get("code") or ln.kind),
            "amount": _money(ln.amount),
        }
        if ln.kind == "EARNING":
            earnings.append(row)
        elif ln.kind == "DEDUCTION":
            deductions.append(row)
        elif ln.kind == "EMPLOYER_CONTRIBUTION":
            employer.append(row)

    office_name = ""
    if emp.primary_office_id:
        office = await db.get(Office, emp.primary_office_id)
        if office:
            office_name = office.name

    settings = get_settings()
    period_label = f"{_MONTHS[period.month]} {period.year}"
    net = Decimal(re.net)
    return {
        "org_name": org.name,
        "org_code": org.code,
        "office_name": office_name,
        "employee_name": emp.full_name,
        "employee_code": emp.employee_code,
        "period_label": period_label,
        "period_year": period.year,
        "period_month": period.month,
        "payslip_no": payslip_no,
        "paid_days": _money(re.paid_days),
        "lop_days": _money(re.lop_days),
        "earnings": earnings,
        "deductions": deductions,
        "employer": employer,
        "gross": _money(re.gross),
        "total_deductions": _money(re.total_deductions),
        "employer_contrib": _money(re.employer_contrib),
        "net": _money(net),
        "net_in_words": amount_in_words_inr(net),
        "verify_url": f"{settings.web_public_url.rstrip('/')}/verify/{payslip_no}",
        "inputs": re.inputs_snapshot or {},
    }


def _pdf_dir(org_id: UUID) -> Path:
    root = Path(get_settings().storage_path) / "payslips" / str(org_id)
    root.mkdir(parents=True, exist_ok=True)
    return root


async def _next_payslip_no(
    db: AsyncSession, *, org: Organization, period: PayrollPeriod
) -> str:
    prefix = f"{org.code}-{period.year}{period.month:02d}-"
    last = await db.scalar(
        select(Payslip.payslip_no)
        .where(Payslip.payslip_no.like(f"{prefix}%"))
        .order_by(Payslip.payslip_no.desc())
        .limit(1)
    )
    seq = 1
    if last and last.startswith(prefix):
        try:
            seq = int(last[len(prefix) :]) + 1
        except ValueError:
            seq = 1
    return f"{prefix}{seq:05d}"


async def generate_for_run_employee(
    db: AsyncSession,
    *,
    run_employee_id: UUID,
    actor_user_id: UUID,
    organization_id: UUID,
    locale: str = "en",
    reason: str | None = None,
    reissue: bool = False,
) -> tuple[Payslip, PayslipVersion, str]:
    """Create or reissue payslip. Returns (payslip, version, plaintext_verify_code)."""
    re = await db.get(PayrollRunEmployee, run_employee_id)
    if re is None:
        raise HTTPException(status_code=404, detail="Run employee not found")
    run = await db.get(PayrollRun, re.run_id)
    if run is None or run.organization_id != organization_id:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.status not in ("FINALIZED", "PAID"):
        raise HTTPException(status_code=400, detail="Run must be finalized")
    if run.dry_run:
        raise HTTPException(status_code=400, detail="Cannot generate from dry run")

    period = await db.get(PayrollPeriod, run.period_id)
    emp = await db.get(Employee, re.employee_id)
    org = await db.get(Organization, organization_id)
    if not period or not emp or not org:
        raise HTTPException(status_code=400, detail="Missing period/employee/org")

    existing = await db.scalar(
        select(Payslip).where(Payslip.run_employee_id == re.id)
    )
    if existing and not reissue:
        raise HTTPException(status_code=409, detail="Payslip already exists; use reissue")
    if reissue and existing is None:
        raise HTTPException(status_code=404, detail="Payslip not found to reissue")

    code = secrets.token_hex(4).upper()
    code_hash = _hash_code(code)

    if existing is None:
        payslip_no = await _next_payslip_no(db, org=org, period=period)
        payslip = Payslip(
            id=uuid4(),
            organization_id=organization_id,
            run_employee_id=re.id,
            employee_id=emp.id,
            period_id=period.id,
            run_id=run.id,
            payslip_no=payslip_no,
            current_version=1,
            verification_code_hash=code_hash,
            status="ACTIVE",
            locale=locale,
        )
        db.add(payslip)
        await db.flush()
        version_no = 1
    else:
        payslip = existing
        # supersede previous CURRENT versions
        prev_versions = (
            await db.scalars(
                select(PayslipVersion).where(
                    PayslipVersion.payslip_id == payslip.id,
                    PayslipVersion.status == "CURRENT",
                )
            )
        ).all()
        for pv in prev_versions:
            pv.status = "SUPERSEDED"
        version_no = payslip.current_version + 1
        payslip.current_version = version_no
        payslip.verification_code_hash = code_hash
        payslip.locale = locale
        payslip_no = payslip.payslip_no

    snapshot = await _build_snapshot(
        db, re=re, period=period, org=org, emp=emp, payslip_no=payslip_no
    )
    pdf_bytes, sha = render_pdf(
        snapshot, locale=locale, version=version_no, verification_hint=code[-4:]
    )
    rel = f"payslips/{organization_id}/{payslip_no}_v{version_no}.pdf"
    from app.core import storage as object_store

    stored = object_store.write_bytes(rel, pdf_bytes)
    # Keep absolute local path when using volume for backward-compatible readers.
    local_path = object_store.storage_root() / stored

    version = PayslipVersion(
        id=uuid4(),
        payslip_id=payslip.id,
        version=version_no,
        snapshot=snapshot,
        pdf_path=str(local_path if local_path.exists() else stored),
        sha256=sha,
        generated_at=datetime.now(UTC),
        generated_by=actor_user_id,
        reason=reason if reissue else "initial",
        status="CURRENT",
    )
    db.add(version)
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="payslip.reissue" if reissue else "payslip.generate",
        entity_type="payslip",
        entity_id=str(payslip.id),
        after={
            "payslip_no": payslip_no,
            "version": version_no,
            "sha256": sha,
            "reason": reason,
        },
    )
    await db.commit()
    await db.refresh(payslip)
    await db.refresh(version)
    return payslip, version, code


async def bulk_generate(
    db: AsyncSession,
    *,
    run_id: UUID,
    actor_user_id: UUID,
    organization_id: UUID,
    locale: str = "en",
) -> PayslipBulkJob:
    run = await db.get(PayrollRun, run_id)
    if run is None or run.organization_id != organization_id:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.status not in ("FINALIZED", "PAID") or run.dry_run:
        raise HTTPException(status_code=400, detail="Run must be finalized (non dry-run)")

    rows = (
        await db.scalars(
            select(PayrollRunEmployee).where(PayrollRunEmployee.run_id == run_id)
        )
    ).all()
    job = PayslipBulkJob(
        id=uuid4(),
        organization_id=organization_id,
        run_id=run_id,
        status="RUNNING",
        total=len(rows),
        done=0,
        failed=0,
        errors=[],
        created_by=actor_user_id,
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    errors: list[dict[str, Any]] = []
    done = 0
    failed = 0
    for re in rows:
        existing = await db.scalar(
            select(Payslip).where(Payslip.run_employee_id == re.id)
        )
        if existing:
            done += 1
            continue
        try:
            await generate_for_run_employee(
                db,
                run_employee_id=re.id,
                actor_user_id=actor_user_id,
                organization_id=organization_id,
                locale=locale,
            )
            done += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            errors.append({"employee_id": str(re.employee_id), "error": str(exc)})

    job.done = done
    job.failed = failed
    job.errors = errors
    job.status = "COMPLETED" if failed == 0 else "COMPLETED_WITH_ERRORS"
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="payslip.bulk_generate",
        entity_type="payslip_bulk_job",
        entity_id=str(job.id),
        after={"total": job.total, "done": done, "failed": failed},
    )
    await db.commit()
    await db.refresh(job)
    return job


async def get_pdf_bytes(
    db: AsyncSession,
    *,
    payslip_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID,
    employee_id: UUID | None,
    own_only: bool,
) -> tuple[bytes, str, Payslip]:
    payslip = await db.get(Payslip, payslip_id)
    if payslip is None or payslip.organization_id != organization_id:
        raise HTTPException(status_code=404, detail="Payslip not found")
    if own_only and (employee_id is None or payslip.employee_id != employee_id):
        raise HTTPException(status_code=403, detail="Not your payslip")
    version = await db.scalar(
        select(PayslipVersion).where(
            PayslipVersion.payslip_id == payslip.id,
            PayslipVersion.version == payslip.current_version,
        )
    )
    if version is None:
        raise HTTPException(status_code=404, detail="Payslip version missing")
    path = Path(version.pdf_path)
    data: bytes | None = None
    if path.is_file():
        data = path.read_bytes()
    else:
        try:
            from app.core import storage as object_store

            data = object_store.read_bytes(version.pdf_path)
        except Exception:  # noqa: BLE001
            data = None
    if data is None:
        raise HTTPException(status_code=404, detail="PDF file missing")
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="payslip.download",
        entity_type="payslip",
        entity_id=str(payslip.id),
        after={"version": version.version, "sha256": version.sha256},
    )
    await db.commit()
    return data, payslip.payslip_no, payslip


async def verify_public(
    db: AsyncSession, *, payslip_no: str, code: str
) -> dict[str, Any]:
    payslip = await db.scalar(select(Payslip).where(Payslip.payslip_no == payslip_no))
    if payslip is None:
        return {"status": "invalid"}
    if _hash_code(code.upper()) != payslip.verification_code_hash:
        return {"status": "invalid"}
    version = await db.scalar(
        select(PayslipVersion).where(
            PayslipVersion.payslip_id == payslip.id,
            PayslipVersion.version == payslip.current_version,
        )
    )
    org = await db.get(Organization, payslip.organization_id)
    emp = await db.get(Employee, payslip.employee_id)
    snap = version.snapshot if version else {}
    name = emp.full_name if emp else ""
    masked = (name[:1] + "***" + name[-1:]) if len(name) > 2 else "***"
    status = "valid"
    if version and version.status == "SUPERSEDED":
        status = "superseded"
    return {
        "status": status,
        "payslip_no": payslip.payslip_no,
        "month": snap.get("period_label"),
        "employer_name": org.name if org else None,
        "employee_name_masked": masked,
        "version": payslip.current_version,
    }


async def queue_email(
    db: AsyncSession,
    *,
    payslip_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID,
) -> dict[str, Any]:
    """Send payslip PDF via SMTP when configured; otherwise record intent only."""
    from app.core.mailer import send_email, smtp_configured

    payslip = await db.get(Payslip, payslip_id)
    if payslip is None or payslip.organization_id != organization_id:
        raise HTTPException(status_code=404, detail="Payslip not found")
    emp = await db.get(Employee, payslip.employee_id)
    to_addr = (emp.email if emp else None) or ""
    status = "not_configured"
    detail = "SMTP is not configured; payslip email was recorded but not sent"
    if smtp_configured() and to_addr:
        try:
            data, payslip_no, _p = await get_pdf_bytes(
                db,
                payslip_id=payslip_id,
                organization_id=organization_id,
                actor_user_id=actor_user_id,
                employee_id=None,
                own_only=False,
            )
            ok = await send_email(
                to=to_addr,
                subject=f"Payslip {payslip_no}",
                body_text=f"Your payslip {payslip_no} is attached.",
                attachment_name=f"{payslip_no}.pdf",
                attachment_bytes=data,
            )
            status = "sent" if ok else "failed"
            detail = "Payslip emailed" if ok else "SMTP send failed"
        except Exception as exc:  # noqa: BLE001
            status = "failed"
            detail = str(exc)
    elif smtp_configured() and not to_addr:
        status = "failed"
        detail = "Employee has no email address"
    await write_audit(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action="payslip.email_requested",
        entity_type="payslip",
        entity_id=str(payslip.id),
        after={"to": to_addr or None, "status": status},
    )
    await db.commit()
    return {
        "status": status,
        "detail": detail,
        "payslip_id": str(payslip.id),
        "to": to_addr or None,
    }
