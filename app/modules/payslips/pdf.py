"""Payslip PDF render — Jinja2 HTML + WeasyPrint, ReportLab fallback on Windows."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.modules.payslips.amount_words import amount_in_words_inr

_TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATE_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)
_WEASY_OK: bool | None = None


def build_context(
    snapshot: dict[str, Any],
    *,
    version: int,
    verification_hint: str,
) -> dict[str, Any]:
    net = Decimal(str(snapshot.get("net", "0")))
    return {
        "org_name": snapshot.get("org_name", ""),
        "office_name": snapshot.get("office_name", ""),
        "employee_name": snapshot.get("employee_name", ""),
        "employee_code": snapshot.get("employee_code", ""),
        "period_label": snapshot.get("period_label", ""),
        "payslip_no": snapshot.get("payslip_no", ""),
        "version": version,
        "paid_days": snapshot.get("paid_days", "0"),
        "lop_days": snapshot.get("lop_days", "0"),
        "earnings": snapshot.get("earnings", []),
        "deductions": snapshot.get("deductions", []),
        "employer": snapshot.get("employer", []),
        "gross": snapshot.get("gross", "0.00"),
        "total_deductions": snapshot.get("total_deductions", "0.00"),
        "net": snapshot.get("net", "0.00"),
        "net_in_words": snapshot.get("net_in_words") or amount_in_words_inr(net),
        "verification_hint": verification_hint,
        "verify_url": snapshot.get("verify_url", ""),
    }


def render_html(
    snapshot: dict[str, Any],
    *,
    locale: str,
    version: int,
    verification_hint: str,
) -> str:
    name = "payslip_ta.html" if locale.startswith("ta") else "payslip_en.html"
    tmpl = _env.get_template(name)
    ctx = build_context(
        snapshot, version=version, verification_hint=verification_hint
    )
    return tmpl.render(**ctx)


def _weasy_available() -> bool:
    global _WEASY_OK
    if _WEASY_OK is not None:
        return _WEASY_OK
    try:
        from weasyprint import HTML  # type: ignore[import-untyped]

        HTML(string="<p>ok</p>").write_pdf()
        _WEASY_OK = True
    except Exception:  # noqa: BLE001
        _WEASY_OK = False
    return _WEASY_OK


def _weasy_pdf(html: str) -> bytes:
    from weasyprint import HTML  # type: ignore[import-untyped]

    return HTML(string=html).write_pdf()


def _stabilize_pdf_bytes(data: bytes) -> bytes:
    """Normalize volatile PDF metadata so SHA-256 is reproducible."""
    import re

    text = data
    text = re.sub(
        rb"/CreationDate\s*\(D:[^)]+\)",
        b"/CreationDate (D:20260101000000Z)",
        text,
    )
    text = re.sub(
        rb"/ModDate\s*\(D:[^)]+\)",
        b"/ModDate (D:20260101000000Z)",
        text,
    )
    text = re.sub(
        rb"/ID\s*\[\s*<[^>]+>\s*<[^>]+>\s*\]",
        b"/ID [<00000000000000000000000000000000> <00000000000000000000000000000000>]",
        text,
    )
    return text


def _reportlab_pdf(snapshot: dict[str, Any], *, version: int) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    info = c._doc.info
    info.title = str(snapshot.get("payslip_no", "payslip"))
    info.author = "KRTime"
    info.creator = "KRTime"
    info.producer = "KRTime"

    y = height - 48
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, y, str(snapshot.get("org_name", "KRTime")))
    y -= 18
    c.setFont("Helvetica", 10)
    c.drawString(40, y, f"Payslip {snapshot.get('payslip_no')} · v{version}")
    y -= 16
    emp_line = (
        f"{snapshot.get('employee_name')} ({snapshot.get('employee_code')}) · "
        f"{snapshot.get('period_label')}"
    )
    c.drawString(40, y, emp_line)
    y -= 24
    c.setFont("Helvetica-Bold", 10)
    c.drawString(40, y, "Earnings")
    y -= 14
    c.setFont("Helvetica", 10)
    for row in snapshot.get("earnings", []):
        c.drawString(50, y, str(row.get("name", "")))
        c.drawRightString(width - 40, y, str(row.get("amount", "")))
        y -= 12
        if y < 80:
            c.showPage()
            y = height - 48
    y -= 8
    c.setFont("Helvetica-Bold", 10)
    c.drawString(40, y, "Deductions")
    y -= 14
    c.setFont("Helvetica", 10)
    for row in snapshot.get("deductions", []):
        c.drawString(50, y, str(row.get("name", "")))
        c.drawRightString(width - 40, y, str(row.get("amount", "")))
        y -= 12
        if y < 80:
            c.showPage()
            y = height - 48
    y -= 16
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, y, f"Net: {snapshot.get('net')} INR")
    y -= 14
    c.setFont("Helvetica", 9)
    c.drawString(40, y, str(snapshot.get("net_in_words", "")))
    c.showPage()
    c.save()
    return _stabilize_pdf_bytes(buf.getvalue())


def render_pdf(
    snapshot: dict[str, Any],
    *,
    locale: str = "en",
    version: int = 1,
    verification_hint: str = "****",
) -> tuple[bytes, str]:
    """Return (pdf_bytes, sha256_hex). Prefer WeasyPrint; fall back to ReportLab."""
    if _weasy_available():
        html = render_html(
            snapshot,
            locale=locale,
            version=version,
            verification_hint=verification_hint,
        )
        pdf = _weasy_pdf(html)
    else:
        # Still render HTML for template coverage / future email body.
        render_html(
            snapshot,
            locale=locale,
            version=version,
            verification_hint=verification_hint,
        )
        pdf = _reportlab_pdf(snapshot, version=version)
    digest = hashlib.sha256(pdf).hexdigest()
    return pdf, digest
