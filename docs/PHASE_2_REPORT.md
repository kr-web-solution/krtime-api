# Phase 2 Report — Attendance

## 1. Summary

Phase 2 delivers the KRTime attendance protocol in `krtime-api`, admin live views, and employee/kiosk app shells: device enrollment/approval, kiosk provision/heartbeat/rotating QR, challenge/complete with ECDSA + BLE HMAC + GPS Haversine + assurance levels, idempotency, attempts log, flags, manual checkout, `docs/ATTENDANCE_PROTOCOL.md`, and protocol unit tests.

## 2. Delivered vs spec

- [x] Device enrollment codes, enroll, approve, revoke (one ACTIVE device)
- [x] Kiosk create/provision/heartbeat/QR/rotate/revoke + ONLINE/DEGRADED/OFFLINE
- [x] Challenge create + complete (CHECKIN/CHECKOUT) with reject codes
- [x] Assurance HIGH/MEDIUM/LOW/REJECT + min policy gates
- [x] Idempotency-Key on challenge/complete
- [x] Attendance sessions, attempts, flags + review + manual checkout
- [x] `GET /api/v1/me/home` mobile aggregate
- [x] Alembic `20261128_0003`
- [x] Admin UI: live attendance + kiosks pages
- [x] Employee app Phase 2 shell (check-in/out/enroll flow + success motion)
- [x] Kiosk app Phase 2 shell (QR display, provision, diagnostics)
- [x] Protocol crypto tests (QR window/tamper/wrong secret, BLE, GPS, assurance, ECDSA tamper, mock reject)
- [x] `docs/ATTENDANCE_PROTOCOL.md`
- [ ] Full Android QR camera + BLE GATT + Keystore CryptoObject wired to live API (shell only)
- [ ] Real-device gate (low-end phone + office tablet) — requires hardware session
- [ ] Presence monitoring (Part 8.7) — deferred to Phase 3
- [ ] Nightly AUTO_CLOSED missed-checkout job — Phase 3/4 with ARQ

## 3. Decisions

- Kiosk auth for heartbeat/QR uses `X-Kiosk-Id` + `X-Kiosk-Secret` (hex secret from provision).
- Late minutes in Phase 2 use office policy grace vs fixed 09:00 until shifts land in Phase 4.
- Presence / geofence events explicitly out of Phase 2 scope.

## 4. Test results

```
pytest → 15 passed
ruff check (Phase 2 modules) → clean
alembic upgrade head → 20261128_0003 applied
```

## 5. Performance

Protocol unit suite only. E2E check-in ≤ 6 s budget awaits device wiring.

## 6. Known issues / risks

- Employee/kiosk apps are UI shells — not yet talking to API over network with Keystore/BLE.
- Concurrent double-submit is guarded by challenge row lock + unique window constraint + idempotency; full HTTP concurrency fixture still thin.
- `late_minutes` without shift table is approximate.
- Real-device BLE advertiser variance still tracked in `docs/HARDWARE_REPORT.md`.

## 7. How to run

```bash
cd krtime-api
alembic upgrade head
uvicorn app.main:app --reload --port 8010

cd ../krtime-admin-ui
npm run dev
# Dashboard → Live attendance / Kiosks
```

## 8. Questions / gate

1. Accept Phase 2 for review and proceed to **Phase 3 (Presence + regularization)** after device smoke, or prioritize wiring Android QR/BLE/Keystore to the live API first?
2. Prefer auto-approve devices on for demo offices during device testing?
