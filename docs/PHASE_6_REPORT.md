# Phase 6 Report — Payslips and self-service

## 1. Summary

Phase 6 adds immutable versioned payslips generated only from finalized payroll runs, Jinja2 HTML templates (English + Tamil), PDF rendering (WeasyPrint preferred, ReportLab fallback), SHA-256 storage, bulk generation with progress, reissue, public verification (no amounts), email queue stub, employee `/payslips/me` + Android shell, admin Payslip center + `/verify/{payslipNo}` page, payroll-register CSV export, and gate tests.

## 2. Delivered vs spec

- [x] Payslip + `payslip_versions` + bulk job tables (Alembic `20261128_0007`)
- [x] Generate only from FINALIZED/PAID non-dry-run snapshots
- [x] Indian net-in-words (thousand / lakh / crore)
- [x] PDF templates en + ta; A4; SHA-256; versioned reissue with reason
- [x] APIs: list, me, view, download (audited), generate, bulk + status, email, reissue, public verify
- [x] Idempotency-Key required on generate / bulk / reissue
- [x] Admin Payslip center (bulk progress) + public verify page
- [x] Employee app Payslips screen shell + `me/home.payslip_count`
- [x] Reports: payroll register CSV
- [ ] Full ARQ async bulk + WebSocket progress (inline job for now)
- [ ] SMTP password-protected PDF email (queued audit only)
- [ ] Visual PDF sign-off on production VPS with Noto Sans Tamil embedded via WeasyPrint
- [ ] Bulk 100-payslip timing gate on VPS

## 3. Decisions

See `DECISIONS.md`: WeasyPrint + ReportLab fallback; inline bulk until ARQ; email stub.

## 4. Test results

- `pytest tests/test_payslips.py` → **4 passed** (amount-in-words, PDF sha stability, reissue hash change, Tamil render)
- `pytest tests/test_payroll_engine.py` + `test_route_permissions.py` → green
- `ruff check` on payslips/reports modules → clean
- `alembic upgrade head` → `20261128_0006` → `20261128_0007` applied
- Dev note: WeasyPrint system libs missing on this Windows host → ReportLab fallback used; Linux VPS should use WeasyPrint + Noto Sans Tamil

## 5. How to verify

1. Finalize a payroll run (Phase 5).
2. Admin → Payslips → select run → Generate all.
3. Download PDF; confirm SHA in `payslip_versions`.
4. Open `/en/verify/{payslip_no}` with verification code (shown once at generate).
5. Employee app → Payslips → list/download shell.

## 6. Gate question

Accept Phase 6 and proceed to **Phase 7 (Hardening and go-live)**?
