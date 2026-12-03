# Attendance protocol (KRTime)

Authoritative implementation of MASTER BUILD PROMPT Part 8. Protocol tests live in `krtime-api/tests/test_attendance_protocol.py`.

## Trust model

QR + BLE + GPS produce **evidence**, not absolute proof. Each session stores an **assurance level** (`HIGH` / `MEDIUM` / `LOW`) plus evidence JSON. The server alone decides time, office (from kiosk), and result.

## Device enrollment

1. Admin `POST /api/v1/devices/enrollment-codes` (`devices.approve`) → one-time code (15 min, hashed).
2. Employee app (logged in) generates ECDSA P-256 key in Android Keystore (biometric-bound when available).
3. `POST /api/v1/devices/enroll` with code + public key + device metadata.
4. Status `PENDING`, or `ACTIVE` if office policy `auto_approve_devices` and no other ACTIVE device.
5. Only one ACTIVE device per employee (partial unique index). Approve revokes previous ACTIVE.
6. Consent record required before challenge creation.

## Kiosk provisioning (browser display — v1 default)

**Kiosk** = a browser tablet (Chrome/Edge kiosk / pinned tab) on `/{locale}/kiosk` in `krtime-admin-ui`, not the deprecated Android kiosk app.

1. Admin `POST /api/v1/kiosks` → provisioning code (15 min); open **Open kiosk display**.
2. Tablet `POST /api/v1/kiosks/provision` → `kiosk_id` + `kiosk_secret` (hex, once). Credentials stored in `sessionStorage` for that browser profile. `ble_capable: false` for web kiosk.
3. Secret stored AES-GCM encrypted (`DATA_ENCRYPTION_KEY`); rotate via `POST /kiosks/{id}/rotate-secret`.
4. Heartbeat every 30 s: `POST /kiosks/heartbeat` with `X-Kiosk-Id` + `X-Kiosk-Secret`.
5. Online status: ONLINE (≤90 s), DEGRADED (≤300 s), else OFFLINE.
6. Current QR: `GET /kiosks/qr` (same headers) — full-screen QR on the display page.

Default office policy: `require_ble: false`, `min_assurance_checkin: MEDIUM`. Employees complete check-in on the phone app (QR + GPS + signature). BLE HIGH remains optional for a future agent.

## Rotating QR (stateless)

- Window `W` = office policy `qr_window_seconds` (10–20, default 15).
- `window = floor(server_now_seconds / W)`
- `code = HMAC_SHA256(kiosk_secret, "QR1" || kiosk_id || window)[:16]`
- Payload: `v1.{kiosk_id}.{window}.{base64url(code)}`
- Server accepts `current`, `current-1`, `current+1`.
- Single-use per `(employee_id, kiosk_id, qr_window, purpose)` via unique constraint on `attendance_challenges`.

## Check-in / check-out sequence

### Phone (employee app)

1. Preconditions: consent, ACTIVE device, network, location. Bluetooth only if office `require_ble` and kiosk is BLE-capable (not v1 web kiosk).
2. Scan or paste QR → `POST /api/v1/attendance/challenges` `{qr_payload, purpose}` + `Idempotency-Key`.
3. If BLE required: GATT connect → read `kiosk_nonce` → write challenge → read `proof`. **MEDIUM path skips BLE** (`kiosk_nonce` / `ble_proof_b64` empty).
4. GPS fix; send even if weak — server decides.
5. Device Keystore signs CANON (biometric gate when available).
6. `POST /api/v1/attendance/challenges/{id}/complete` + signature + `Idempotency-Key`.

### Canonical string

```
ATT1\n{challenge_id}\n{server_nonce}\n{purpose}\n{client_ts_ms}\n{lat},{lng},{accuracy}\n{kiosk_nonce}\n{ble_proof_b64}\n{rssi}\n{app_version}
```

Signature: ECDSA P-256 SHA-256 over UTF-8 CANON.

### BLE GATT

- One custom service UUID per kiosk (random v4 at create).
- Characteristics: `kiosk_nonce` (read), `challenge` (write), `proof` (read + notify).
- `ble_proof = HMAC_SHA256(kiosk_secret, "BLE1" || challenge_id || server_nonce || device_id || kiosk_nonce)`
- Advertise service UUID + short kiosk tag only — no PII.

### Server completion (single transaction)

1. `SELECT … FOR UPDATE` challenge — must be `ISSUED`, unexpired, bound to employee.
2. Time skew `|server_ms - client_ts_ms| ≤ 120000`.
3. Verify ECDSA with stored public key.
4. Recompute BLE proof if evidence present (constant-time compare).
5. GPS (Haversine to office lat/lng):
   - `GPS_PASS`: distance ≤ radius AND accuracy ≤ max
   - `GPS_WEAK`: inside but poor accuracy, OR outside by ≤ radius + accuracy
   - `GPS_FAIL`: otherwise; `is_mock` → FAIL + `MOCK_LOCATION` flag
6. Assurance:

| Evidence | Level |
| --- | --- |
| sig + BLE_OK + GPS_PASS | HIGH |
| sig + (BLE_OK + GPS_WEAK) or (no BLE required + GPS_PASS) | MEDIUM |
| sig + GPS_WEAK without BLE | LOW |
| bad sig / used challenge / GPS_FAIL without BLE_OK | REJECT |

7. Compare to `min_assurance_checkin` / `min_assurance_checkout`.
8. CHECKIN → OPEN session; CHECKOUT → close OPEN session, set `total_minutes`.
9. Idempotent replay returns original response.

## Manual checkout

`POST /attendance/sessions/{id}/manual-checkout` (`attendance.manual_checkout`): reason required, source `MANUAL`, assurance `LOW`, audited.

## Reject reason codes

`QR_EXPIRED`, `QR_INVALID`, `KIOSK_OFFLINE_OR_REVOKED`, `NOT_ASSIGNED_TO_OFFICE`, `DEVICE_NOT_APPROVED`, `SIGNATURE_INVALID`, `CHALLENGE_USED_OR_EXPIRED`, `BLE_REQUIRED_NOT_FOUND`, `GPS_ACCURACY_LOW`, `GPS_OUTSIDE_OFFICE`, `MOCK_LOCATION_DETECTED`, `ALREADY_CHECKED_IN`, `NOT_CHECKED_IN`, `ASSURANCE_BELOW_POLICY`, `APP_UPDATE_REQUIRED`, `CONSENT_REQUIRED`, `TIME_SKEW`.

UI should show plain English + Tamil next-step copy (employee app i18n).

## Anomaly flags

Stored in `attendance_flags`, reviewed via `attendance.review_flags`:  
`MOCK_LOCATION`, `KEY_NOT_HARDWARE_BACKED`, `MISSED_CHECKOUT`, `TIME_SKEW`, `LOW_ASSURANCE_STREAK`, etc. Never auto-penalty.

## Presence (deferred)

Part 8.7 presence monitoring is **Phase 3** — not implemented in Phase 2.

## API surface (Phase 2)

| Method | Path | Auth |
| --- | --- | --- |
| POST | `/api/v1/devices/enrollment-codes` | `devices.approve` |
| POST | `/api/v1/devices/enroll` | authenticated employee |
| GET | `/api/v1/devices` | `devices.view` |
| POST | `/api/v1/devices/{id}/approve` | `devices.approve` |
| POST | `/api/v1/devices/{id}/revoke` | `devices.revoke` |
| POST | `/api/v1/kiosks` | `kiosks.manage` |
| POST | `/api/v1/kiosks/provision` | public (code) |
| POST | `/api/v1/kiosks/heartbeat` | kiosk headers |
| GET | `/api/v1/kiosks/qr` | kiosk headers |
| POST | `/api/v1/attendance/challenges` | `attendance.view` |
| POST | `/api/v1/attendance/challenges/{id}/complete` | `attendance.view` |
| GET | `/api/v1/attendance/live` | `attendance.view` |
| GET | `/api/v1/me/home` | authenticated |
