# Architecture — KRTime

Modular-monolith HRMS split into **three** deployables for v1:

| Project | Role |
| --- | --- |
| `krtime-api` | FastAPI, async SQLAlchemy, Alembic, Valkey, workers |
| `krtime-admin-ui` | Next.js App Router — Org Admin, Office Admin, browser kiosk display, payslip verify |
| `krtime-employee-app` | Kotlin Compose employee app (MEDIUM check-in: QR + GPS + signature) |

BLE HIGH assurance may return later as an optional thin Android agent — not required for v1. Browser kiosk lives in `krtime-admin-ui`.

## Backend

`router → service → models`. Domain modules under `app/modules/*`.

Cross-cutting: JWT/RBAC (`authorize` + RLS), hash-chained audit, Argon2id, Decimal payroll engine, payslip PDF (WeasyPrint / ReportLab fallback).

## Security (Phase 7)

- Request id + security headers + Valkey API rate limit
- Login brute-force limits
- Last Super Admin guard
- Traefik TLS/HSTS in production (labels example under `infra/traefik`)

## Ops

- `infra/docker` compose (dev/prod memory limits)
- `infra/backup` pg_dump + restic
- `infra/monitoring` Prometheus scrape + alerts
- `infra/load` Locust + k6 smoke
