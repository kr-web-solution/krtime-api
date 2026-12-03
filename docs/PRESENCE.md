# Presence monitoring (KRTime Phase 3)

Optional module. Disabled unless **both**:

1. `offices.policy.monitoring_enabled = true` (**default is false** — opt-in per branch)
2. Employee accepted current `monitoring` consent notice (shown in-app; not auto-accepted)

## Lifecycle

- **Check-in success** → if enabled + consented, create `presence_sessions` (`INSIDE`) and return geofence config on the check-in response (`monitoring.geofence`).
- **App** starts a foreground service that sends periodic **heartbeats** (`DWELL` / `EXIT` / `LOCATION_UNAVAILABLE`) to `POST /api/v1/presence/events` while the attendance session is OPEN. Geofence enter/exit is decided **server-side with haversine** against the office lat/lng/radius (not the OS Geofence API).
- **Events** batched with idempotent `client_event_id`.
- **Check-out / manual checkout** → state `SESSION_CLOSED`, `monitoring_active = false`.

## State machine

```
INSIDE --EXIT--> POSSIBLE_EXIT --(exit_minutes)--> OUTSIDE_SUSPECTED
POSSIBLE_EXIT --ENTER--> RETURNED --DWELL/ENTER--> INSIDE
OUTSIDE_SUSPECTED --ENTER--> RETURNED
any --LOCATION_UNAVAILABLE--> LOCATION_UNAVAILABLE --signal--> UNCERTAIN --> INSIDE|POSSIBLE_EXIT
any --checkout--> SESSION_CLOSED
```

Promotion job (every minute): `python -m app.scripts.presence_jobs promote`  
Retention (daily): `python -m app.scripts.presence_jobs purge --days 60`

## Alerts

`OUTSIDE_SUSPECTED` / `OUTSIDE_GEOFENCE` create an open `presence_alerts` row with disclaimer: may be GPS/battery — **never auto-misconduct**. Managers with `presence.view` for that office (branch) also receive an in-app / FCM notification (`presence.left_geofence`); optional SMTP when configured. Review via Admin Live tracking / `POST /presence/alerts/{id}/review`.

## Multi-branch ops

Offices act as **branches**. Live desk supports multi-office filter, per-branch KPI cards (`GET /api/v1/reports/branches/live`), shift coverage (expected vs present), and short-window presence trails (`GET /api/v1/presence/sessions/{id}/events`).

## Consent gate

Event ingestion returns `403 CONSENT_REQUIRED` if monitoring consent is missing or office policy disables monitoring. No events accepted without both. Admins can publish notices via `POST /api/v1/consent/notices` (`settings.manage`).

## Office policy keys

| Key | Meaning |
|-----|---------|
| `monitoring_enabled` | Allow presence after consent |
| `presence_exit_minutes` | POSSIBLE_EXIT → OUTSIDE_SUSPECTED window (default 15) |
| `require_face` | Face check at punch (if enabled elsewhere) |
| `auto_approve_devices` | Trusted-device auto-approve |
