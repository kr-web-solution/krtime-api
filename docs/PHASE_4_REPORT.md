# Phase 4 Report — Core HR

## 1. Summary

Phase 4 delivers shifts/holidays, leave (ledger-derived balances, requests, approve/reject/cancel, monthly accrual job), regularization (creates/updates attendance as `REGULARIZED`), overtime approval stub, notifications (in-app + push-token register), employee transfer/offboard/onboarding checklist, admin HR desk, and employee Leave shell.

## 2. Delivered vs spec

- [x] Shifts CRUD (`/api/v1/shifts`)
- [x] Holiday calendars + days (`/api/v1/holidays`)
- [x] Leave types/policies, ledger, balances, requests + accrual CLI
- [x] Regularization request → approve updates/creates session
- [x] Overtime request/approve
- [x] Notifications list/read/push-token
- [x] Transfer, offboard, onboarding checklist, assignment-on-date
- [x] Alembic `20261128_0005`
- [x] Admin HR desk; employee Leave & regularization shell
- [x] Gate tests: leave ledger, assignment-by-date, notification markers
- [ ] Full FCM/email providers (queued/skipped markers only)
- [ ] Document upload/verify for onboarding (documents stub flagged false)
- [ ] Multi-level leave approver chain (single approver for now)

## 3. Decisions

- Leave balance is always derived from `leave_ledger` (no authoritative balance table).
- Accrual idempotent via `ref_id=accrual:{year}:{month}:{employee}:{type}`.
- Push/email delivery is marked queued/skipped until provider credentials land.

## 4. Test results

```
pytest → 31 passed
alembic upgrade head → 20261128_0005 applied
```

## 5. Jobs

```bash
python -m app.scripts.leave_accrual --year 2026 --month 11
```

## 6. Gate question

Accept Phase 4 and proceed to **Phase 5 (Salary & payroll)**?
