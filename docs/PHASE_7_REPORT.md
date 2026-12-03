# Phase 7 Report — Hardening and go-live

## 1. Summary

Phase 7 hardens the API (request id, security headers, Valkey rate limits), enforces last-Super-Admin protection, documents the threat model and privacy posture, ships backup/restore scripts, Prometheus alerts, Locust/k6 load smoke, runbooks, user guides, a11y/Tamil/Lite checklist, and Part 17.1 acceptance tracking. Automated gates cover SOD/immutability contracts, anti-escalation, super-admin guard, security headers, and prior phase suites.

## 2. Delivered vs spec

- [x] Security review artifacts vs Part 15 (`THREAT_MODEL.md`, headers, rate limits, SOD, last SA)
- [x] Threat model document
- [x] Load scripts (Locust 100-VU profile + k6 burst smoke)
- [x] Backup + restore scripts (restic optional)
- [x] Monitoring scrape + `alerts.yml`
- [x] Accessibility / Tamil / Lite checklist
- [x] Runbook + user guides + privacy doc
- [x] Deploy/rollback rehearsal steps in RUNBOOK
- [x] Acceptance matrix `ACCEPTANCE_17_1.md`
- [ ] Owner **sign-off** on field items (≤6s check-in, APK size on device, full a11y/Tamil visual, restore drill on VPS, 100-VU against production-like host)
- [ ] Dependabot/secret-scan CI wiring on each remote (process note)
- [ ] GlitchTip / Uptime Kuma optional containers (documented, not mandatory)

## 3. Decisions

See `DECISIONS.md` (rate-limit fail-open; load gate on VPS; acceptance sign-off table).

## 4. Test results

- `pytest` Phase 7 + regression subset → **24 passed** (acceptance, super-admin guard, security middleware, routes, RBAC, payslips, payroll engine)
- `ruff` clean on new modules

## 5. How to verify

1. `pytest` in `krtime-api`
2. Hit `/health/live` — confirm `X-Request-Id`, `X-Content-Type-Options`
3. Dry-run `infra/backup/backup.sh` against staging DB
4. Optional: Locust/k6 against staging
5. Walk `docs/ACCEPTANCE_17_1.md` with product owner

## 6. Gate decision

**Accepted** — Phase 7 engineering delivery (2026-11-28).

Remaining before production cutover: owner field sign-off in `docs/ACCEPTANCE_17_1.md` (device timings, visual a11y/Tamil, VPS restore drill, 100-VU load on staging).
