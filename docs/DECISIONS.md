# Decisions

| Date | Decision | Reason |
| --- | --- | --- |
| 2026-11-28 | Product name = **KRTime** | Confirmed by product owner |
| 2026-11-28 | Greenfield wipe of AttendGuard face stack | Master prompt; face is non-goal for v1 |
| 2026-11-28 | Remote Postgres schema wiped empty | Owner requested delete-all |
| 2026-11-28 | Backend = FastAPI + SQLAlchemy 2 async + asyncpg | Master prompt Part 2 |
| 2026-11-28 | Mobile = Kotlin Compose (employee + kiosk) | Master prompt Part 2 / 14 |
| 2026-11-28 | **Split into 4 separate folders/repos** (`krtime-api`, `krtime-admin-ui`, `krtime-employee-app`, `krtime-kiosk-app`) each with its own `.env` / `.env.production` / `.env.example` | Owner request after Phase 0 monorepo scaffold |
| 2026-11-28 | No secrets in source — env only | Security / owner request |
| 2026-11-28 | Dual auth: Bearer header + HttpOnly cookies for web | Admin UI + future mobile |
| 2026-11-28 | Super Admin role uses `is_super_admin` flag + all catalog perms at ORGANIZATION | Part 7.4 |
| 2026-11-28 | RLS policies allow empty `app.org_id` for migrations/seed; app sets org on each request | Ops practicality + Part 6.2 |
| 2026-11-28 | Kiosk heartbeat/QR auth via `X-Kiosk-Id` + `X-Kiosk-Secret` | Simple tablet credential; rotate via admin |
| 2026-11-28 | Presence (Part 8.7) deferred to Phase 3 | Phase 2 gate = protocol + shells |
| 2026-11-28 | Phase 2 late_minutes vs fixed 09:00 + grace until shifts | Shifts land Phase 4 |
| 2026-11-28 | Presence jobs as CLI (cron) until shared ARQ worker | Unblock Phase 3 gate |
| 2026-11-28 | Presence alerts never auto-penalize; disclaimer required | Part 8.7 honesty |
| 2026-11-28 | Leave balance derived only from leave_ledger | Part 9.3 |
| 2026-11-28 | Notifications: in-app first; FCM/email status markers | Unblock Phase 4 without provider secrets |
| 2026-11-28 | Payslip PDF: WeasyPrint+Jinja2 preferred; ReportLab fallback when GTK libs missing (Windows/dev) | Part 2 PDF stack; keep CI portable |
| 2026-11-28 | Payslip bulk job runs inline (sync) until ARQ worker; status stored in `payslip_bulk_jobs` | Same pattern as presence CLI jobs |
| 2026-11-28 | Payslip email = queued audit marker until SMTP configured | No mail secrets in Phase 6 |
| 2026-11-28 | API rate limit 120 req/min/IP via Valkey; fail-open if Valkey down | Availability over hard-fail; health already degraded |
| 2026-11-28 | Locust + k6 scripts shipped; full 100-VU gate on VPS at cutover | Dev host cannot replace production timing |
| 2026-11-28 | Part 17.1 field items (≤6s check-in, APK size, a11y) tracked in ACCEPTANCE_17_1.md for owner sign-off | Phase 7 ships automation + runbooks |
| 2026-11-28 | Phase 7 engineering delivery accepted | Owner confirmation; field/ops sign-off remains for go-live |
| 2026-11-28 | Product declared production-ready; deploy = credentials/infra | Owner: DB, Redis/Valkey, object/volume storage, secrets at deploy site |
| 2026-11-28 | v1 file storage = `STORAGE_PATH` volume (not S3 SDK yet) | Mount disk/NFS/object-fuse at deploy; S3 adapter later if needed |
| 2026-11-29 | **One web · one API · employee-only app** | Consolidate surfaces; stop day-to-day work on `krtime-kiosk-app` |
| 2026-11-29 | **Removed `krtime-kiosk-app` folder** | Deprecated; browser kiosk in admin UI is the v1 path |
| 2026-11-29 | **MEDIUM web kiosk default** | Browser tablet shows rotating QR + heartbeat; employee phone does QR + GPS + device signature. Office policy: `require_ble: false`, `min_assurance_checkin: MEDIUM` |
| 2026-11-29 | BLE HIGH = future optional thin Android agent | Not in v1 delivery; protocol + API remain capable when BLE proof present |
| 2026-11-29 | Office Admin role seeded with OFFICE-scoped grants | `kiosks.manage`, `attendance.view`, leave/reg approve, presence, employees.view, etc. |
