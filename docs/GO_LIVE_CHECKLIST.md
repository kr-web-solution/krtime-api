# KRTime go-live checklist

Use before first production cutover.

## Infrastructure

- [ ] Postgres reachable; `alembic upgrade head` applied
- [ ] Valkey running (`VALKEY_URL`)
- [ ] API image healthy: `GET /health/ready` → 200
- [ ] ARQ worker running (`python -m arq app.workers.runner.WorkerSettings` or compose `worker` service)
- [ ] Dokploy domains: UI `attendance.krwebsolution.com` → web:3000, API `api-attendance.krwebsolution.com` → api:8000
- [ ] `REFRESH_COOKIE_SECURE=true` on HTTPS
- [ ] Persistent volume for `STORAGE_PATH`
- [ ] Secrets rotated (`JWT_SECRET`, `DATA_ENCRYPTION_KEY`) — not example placeholders

## App config

- [ ] Admin UI built with `NEXT_PUBLIC_API_URL=https://attendance.krwebsolution.com` (or your API host)
- [ ] Employee APK built with matching `API_BASE_URL`
- [ ] CORS includes admin origin
- [ ] Optional: SMTP + FCM configured for digests / push

## Org setup

- [ ] Bootstrap Super Admin created
- [ ] Offices created with GPS + geofence
- [ ] Per branch: enable **monitoring_enabled** only where intended
- [ ] Publish current **privacy** + **monitoring** consent notices (Offices → Consent notices)
- [ ] Office Managers assigned with office scope
- [ ] Employees have primary office + shift
- [ ] Kiosk QR verified at each branch

## Smoke (production)

- [ ] Admin login + Live tracking loads
- [ ] Branch KPI cards return for scoped offices
- [ ] Employee login → **consent screens** (not silent) → onboarding → check-in
- [ ] Presence heartbeats only when monitoring enabled + monitoring consent accepted
- [ ] Geofence exit creates alert + manager notification
- [ ] Attendance CSV export respects office scope
- [ ] Manual checkout + alert review work

## Rollback

- [ ] Previous image tags noted
- [ ] DB backup taken (see `docs/RUNBOOK.md`)
