# Runbook — KRTime

## Repos

| Project | Path | Env files |
| --- | --- | --- |
| API | `krtime-api/` | `.env`, `.env.example`, `.env.production` |
| Admin UI | `krtime-admin-ui/` | same |
| Employee app | `krtime-employee-app/` | same |

## Local API

```bash
cd krtime-api
cp .env.example .env   # fill secrets
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8010
pytest
```

Docker:

```bash
cd krtime-api
docker compose -f infra/docker/compose.dev.yml --env-file .env up --build
```

## Admin UI

```bash
cd krtime-admin-ui
cp .env.example .env
npm install
npm run dev
```

## Android

Open `krtime-employee-app` in Android Studio. `.env` → `BuildConfig`.

## Backup

```bash
export DATABASE_URL=...
export BACKUP_DIR=./data/backups
# optional: RESTIC_REPOSITORY + RESTIC_PASSWORD
bash infra/backup/backup.sh
```

## Restore drill (monthly + before go-live)

1. Take a fresh dump on staging.
2. `bash infra/backup/restore.sh path/to/dump` (type `RESTORE`).
3. `alembic upgrade head`
4. Hit `/health/ready` — expect `database: true`.
5. Spot-check: login, one employee, one finalized payslip download.
6. Record date/result in go-live checklist.

**Targets:** RPO 24 h · RTO 2 h.

## Monitoring

- Prometheus scrapes `api:8010/metrics` (internal only).
- Alerts: `infra/monitoring/alerts.yml` (API down, 5xx, ready probe, backup, kiosk offline).
- Simulate failure: stop API container → confirm KRTimeAPIDown; restore container.

## Load smoke

```bash
# Locust
locust -f infra/load/locustfile.py --host http://127.0.0.1:8010 --users 100 --spawn-rate 20 --run-time 3m --headless

# k6
k6 run -e BASE_URL=http://127.0.0.1:8010 infra/load/k6-smoke.js
```

## Production deploy + rollback rehearsal

1. **Pre-deploy:** fill `.env.production` (API / admin / Android) — hosts default to `attendance.krwebsolution.com` / `app.krwebsolution.com`; `alembic upgrade head`.
2. **Deploy:** from `krtime-api`:  
   `docker compose -f infra/docker/compose.prod.yml --env-file .env.production pull && up -d`  
   Confirm **worker** command is ARQ (`python -m arq app.workers.runner.WorkerSettings`).
3. **Gate:** `/health/ready` 200; Traefik routes green; worker logs show ARQ started; Valkey reachable.
4. **Post-deploy ops:** Offices → enable `monitoring_enabled` per branch; publish privacy + monitoring consent notices; rebuild admin UI + release APK with prod API URL.
5. **Rollback:** `docker compose ... up -d` previous image tags; DB migrate down only if migration is reversible and rehearsed — prefer forward-fix otherwise.
6. Record rehearsal date in `docs/PHASE_7_REPORT.md` / change log.

### Deploy-time secrets checklist (owner)

| Item | Where | Notes |
| --- | --- | --- |
| Postgres | `DATABASE_URL` | `postgresql+asyncpg://…` |
| Valkey/Redis | `VALKEY_URL` | `redis://valkey:6379/0` in compose |
| JWT + encryption | `JWT_SECRET`, `DATA_ENCRYPTION_KEY` | Generate strong secrets; never reuse from .example |
| Bootstrap admin | `BOOTSTRAP_ADMIN_*` | First Super Admin |
| Public URLs / CORS | `API_PUBLIC_URL`, `WEB_PUBLIC_URL`, `CORS_ORIGINS` | HTTPS; `REFRESH_COOKIE_SECURE=true` |
| Traefik hosts | `TRAEFIK_API_HOST`, `TRAEFIK_WEB_HOST` | Match public DNS |
| File storage | `STORAGE_PATH` | Mount persistent volume (payslips/uploads) |
| SMTP (optional) | `SMTP_*` | Payslip email + geofence manager digest |
| FCM (optional) | `FCM_*` | Push; apps also need sender/pin in Android `.env` |
| Admin UI | `NEXT_PUBLIC_API_URL` | Build-time API origin |
| Android APKs | `API_BASE_URL` | Production API; rebuild release APKs after setting |
| Consent notices | Admin → Offices | Publish current privacy + monitoring versions before go-live |
| Branch monitoring | Office policy | `monitoring_enabled` defaults **off** — enable per office |

## Incidents

| Symptom | First action |
| --- | --- |
| API 503 ready | Check Postgres + Valkey |
| Login 429 | Valkey login keys / abuse |
| Kiosk offline | Heartbeat + revoke/reprovision |
| Payroll stuck | Check run status + SOD users |
| Payslip PDF missing | `STORAGE_PATH` volume + `payslip_versions.pdf_path` |
