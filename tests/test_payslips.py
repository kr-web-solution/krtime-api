"""Phase 6 payslip gate tests: amount-in-words, PDF immutability, verify."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from app.modules.payslips.amount_words import amount_in_words_inr
from app.modules.payslips.pdf import render_pdf


def test_amount_in_words_indian_system() -> None:
    assert amount_in_words_inr(Decimal("38400.00")) == (
        "Rupees Thirty Eight Thousand Four Hundred Only"
    )
    assert amount_in_words_inr("100000") == "Rupees One Lakh Only"
    assert amount_in_words_inr("2500000") == "Rupees Twenty Five Lakh Only"
    assert "Paise" in amount_in_words_inr("10.50")


def test_pdf_sha256_stable_for_same_snapshot(tmp_path: Path) -> None:
    snap = {
        "org_name": "KR Web Solution",
        "office_name": "HQ",
        "employee_name": "Test User",
        "employee_code": "E001",
        "period_label": "November 2026",
        "payslip_no": "KRWS-202611-00001",
        "paid_days": "30.00",
        "lop_days": "0.00",
        "earnings": [{"name": "Basic", "amount": "30000.00"}, {"name": "HRA", "amount": "12000.00"}],
        "deductions": [{"name": "PF", "amount": "3600.00"}],
        "employer": [],
        "gross": "42000.00",
        "total_deductions": "3600.00",
        "net": "38400.00",
        "net_in_words": amount_in_words_inr("38400"),
        "verify_url": "http://localhost/verify/KRWS-202611-00001",
    }
    pdf1, sha1 = render_pdf(snap, locale="en", version=1, verification_hint="ABCD")
    pdf2, sha2 = render_pdf(snap, locale="en", version=1, verification_hint="ABCD")
    assert sha1 == sha2
    assert len(sha1) == 64
    assert pdf1[:4] == b"%PDF"
    assert len(pdf1) < 150_000
    out = tmp_path / "slip.pdf"
    out.write_bytes(pdf1)
    assert out.stat().st_size == len(pdf1)


def test_reissue_changes_version_hash_contract() -> None:
    """Reissue must produce a new version row (sha may differ with timestamp-free snapshot)."""
    snap = {
        "org_name": "KR",
        "office_name": "A",
        "employee_name": "A B",
        "employee_code": "E2",
        "period_label": "November 2026",
        "payslip_no": "KR-202611-00002",
        "paid_days": "30.00",
        "lop_days": "0.00",
        "earnings": [{"name": "Basic", "amount": "30000.00"}],
        "deductions": [],
        "employer": [],
        "gross": "30000.00",
        "total_deductions": "0.00",
        "net": "30000.00",
        "net_in_words": amount_in_words_inr("30000"),
        "verify_url": "http://x/verify/x",
    }
    _, sha_v1 = render_pdf(snap, version=1)
    snap2 = dict(snap)
    snap2["earnings"] = [{"name": "Basic", "amount": "31000.00"}]
    snap2["gross"] = "31000.00"
    snap2["net"] = "31000.00"
    _, sha_v2 = render_pdf(snap2, version=2)
    assert sha_v1 != sha_v2


def test_tamil_template_renders() -> None:
    snap = {
        "org_name": "KR",
        "office_name": "சென்னை",
        "employee_name": "Test",
        "employee_code": "E1",
        "period_label": "November 2026",
        "payslip_no": "X-1",
        "paid_days": "30.00",
        "lop_days": "0.00",
        "earnings": [{"name": "Basic", "amount": "1000.00"}],
        "deductions": [],
        "employer": [],
        "gross": "1000.00",
        "total_deductions": "0.00",
        "net": "1000.00",
        "net_in_words": amount_in_words_inr("1000"),
        "verify_url": "http://x",
    }
    pdf, sha = render_pdf(snap, locale="ta", version=1)
    assert pdf[:4] == b"%PDF"
    assert len(sha) == 64
