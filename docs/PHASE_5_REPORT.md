# Phase 5 Report — Salary and payroll

## 1. Summary

Phase 5 delivers configurable salary components/templates/revisions (maker-checker), statutory rules (disabled until validated), payroll periods/runs with Decimal calculation engine (FIXED / PERCENT_OF / ATTENDANCE_RATE / MANUAL, mid-month revision split, proration), dry-run, review/approve/finalize/paid transitions with separation of duties, bank CSV export, loans/advances, reimbursements, admin Payroll UI, and gate tests.

## 2. Delivered vs spec

- [x] Salary components + templates + revisions (creator cannot approve)
- [x] Statutory rules framework (default disabled; validate endpoint)
- [x] Payroll periods/runs + calculate + state machine
- [x] Pure Decimal engine + mid-month segment split
- [x] Validation exceptions (missing revision, open session, pending leave/reg, bank)
- [x] Finalize locks period; loan EMI + reimbursement pickup
- [x] Bank CSV export
- [x] Loans + reimbursements APIs
- [x] Alembic `20261128_0006`
- [x] Admin Payroll page
- [x] Gate tests: reconcile, golden sample, mid-month split, proration, idempotence
- [ ] Hypothesis property suite (unit tests cover reconcile; expand later)
- [ ] Full statutory PF/ESI slab evaluation (framework only until validated rates)
- [ ] Payslip PDF generation — **Phase 6**

## 3. Decisions

- Engine is pure (`app/modules/payroll/engine.py`); no floats.
- Dry runs never finalize.
- Preparer ≠ approver for payroll approve; preparer ≠ finalize.

## 4. Test results

- `alembic upgrade head` → `20261128_0005` → `20261128_0006` applied
- `pytest tests/test_payroll_engine.py` → **5 passed** (reconcile / golden 42000→38400 / mid-month split / LOP / idempotence)
- `ruff check` on payroll/salary/loans modules → clean
- Engine fix: segment weight kept full-precision; PERCENT_OF bases use unweighted amounts (no double-weight)

## 5. Gate question

Accept Phase 5 and proceed to **Phase 6 (Payslips & self-service)**?
