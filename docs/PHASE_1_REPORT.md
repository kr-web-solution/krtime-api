# Phase 1 Report — Core platform

## 1. Summary

Phase 1 delivers multi-tenant core platform for **KRTime** in `krtime-api` and `krtime-admin-ui`: organizations/offices/departments/designations, users with Argon2id + JWT access + rotating refresh cookies, employees CRUD + office assignments, dynamic RBAC (catalog sync, authorize, anti-escalation on permission grants, role assignments with no self-assign), hash-chained audit log, consent notices/accept, Alembic migration + seed (demo org KRWS, 2 offices, Super Admin from env), and admin login + dashboard shell.

## 2. Delivered vs spec

- [x] Organizations / offices / departments / designations
- [x] Auth: login, refresh rotation + reuse detection, logout, me, change-password
- [x] Employees CRUD + assignments + history row on update
- [x] Dynamic RBAC catalog (64 permissions), roles, permission matrix update, assignments, effective-permissions
- [x] Anti-escalation on grant + cannot self-assign role
- [x] Audit hash chain + verify endpoint
- [x] Consent current/accept/list
- [x] Seed + RLS policies (soft when `app.org_id` unset)
- [x] Admin UI: real login + dashboard (org/offices/employees/roles)
- [x] Route permission declaration test + catalog/anti-escalation/hash unit tests
- [ ] Full cross-tenant HTTP integration suite against two orgs (unit authorize checks org mismatch; expand in hardening)
- [ ] Full RBAC admin matrix UI (diff bar / preview) — API ready; richer UI in follow-up

## 3. Decisions

Logged in `docs/DECISIONS.md`. Phase 1 choices: cookie + bearer dual auth for web; `/me` is authenticated without a catalog permission; Super Admin role flagged `is_super_admin` and receives all permissions at ORGANIZATION.

## 4. Test results

```
pytest → 6 passed
ruff check → clean
alembic upgrade head → 20261128_0002 applied
python -m app.scripts.seed → org=KRWS
```

## 5. Performance

Not measured this phase (no Android/APK change). API smoke only.

## 6. Known issues / risks

- Valkey required for rate-limit/cache; login still works if Valkey down (rate limit skipped).
- Admin dashboard is a Phase 1 shell (lists), not the full Part 13 navigation.
- Cross-tenant automated HTTP suite still thin — rely on `authorize()` org equality + list filters; add multi-org fixtures next.
- Bootstrap admin password must be changed (`must_change_password=True`).

## 7. How to run

```bash
cd krtime-api
# .env with DATABASE_URL, JWT_SECRET, BOOTSTRAP_ADMIN_*
alembic upgrade head
python -m app.scripts.seed
uvicorn app.main:app --reload --port 8010

cd ../krtime-admin-ui
# .env NEXT_PUBLIC_API_URL=http://localhost:8010
npm run dev
```

Login with `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD` from `krtime-api/.env`.

## 8. Questions

1. Confirm Phase 1 accepted to start **Phase 2 (Attendance)**?
2. Prefer expanding admin RBAC matrix UI before Phase 2, or proceed to attendance protocol?
