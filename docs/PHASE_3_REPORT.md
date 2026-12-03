# Phase 3 Report — Presence monitoring

## 1. Summary

Phase 3 adds optional, consent-gated presence monitoring: presence sessions/events/alerts, Part 8.7 state machine, event ingestion with idempotent `client_event_id`, promote + retention jobs, check-in/out hooks, admin Presence live/alerts UI, employee transparency shell, and docs/tests.

## 2. Delivered vs spec

- [x] `presence_sessions` / `presence_events` / `presence_alerts` + Alembic `20261128_0004`
- [x] State machine: INSIDE → POSSIBLE_EXIT → OUTSIDE_SUSPECTED / RETURNED / LOCATION_UNAVAILABLE / UNCERTAIN / SESSION_CLOSED
- [x] Event batch `POST /presence/events` (consent + `monitoring_enabled` enforced)
- [x] Live office view, alerts list/review, employee `/presence/mine` + `/mine/events`
- [x] Start presence on check-in when policy+consent; close on check-out/manual checkout
- [x] Promote job + retention purge CLI (`app.scripts.presence_jobs`)
- [x] Monitoring consent notice seeded (`consent_type=monitoring`)
- [x] Admin Presence page; employee Presence & privacy shell
- [x] State-machine unit tests; `docs/PRESENCE.md`
- [ ] Android geofence + WorkManager battery day-test on low-end device (hardware gate)
- [ ] Full ARQ worker process (CLI jobs ready for cron; ARQ wiring can land with Phase 4 jobs)

## 3. Decisions

- Alerts carry a fixed GPS/battery disclaimer; no auto-penalty path.
- Jobs exposed as CLI for cron until shared ARQ worker is introduced.
- Regularization remains **Phase 4** (not in this gate).

## 4. Test results

```
pytest → 24 passed
ruff check (presence modules) → clean
alembic upgrade head → 20261128_0004 applied
python -m app.scripts.seed → org=KRWS (+ monitoring consent)
```

## 5. How to run jobs

```bash
# every minute
python -m app.scripts.presence_jobs promote
# daily
python -m app.scripts.presence_jobs purge --days 60
```

Enable monitoring on an office: set `policy.monitoring_enabled: true` (and optionally `presence_exit_minutes`). Employee must accept the `monitoring` consent notice.

## 6. Questions / gate

1. Accept Phase 3 and proceed to **Phase 4 (Core HR: leave, shifts, regularization, notifications)**?
2. Prefer enabling `monitoring_enabled` on demo offices in seed for QA?
