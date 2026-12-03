# BLE HIGH thin agent (Phase C)

Optional Android process that advertises/kiosk-GATT proves proximity for **HIGH** assurance.

## Status
Not required for v1 MEDIUM (web kiosk QR + phone GPS + device signature).

## When to build
1. Office tablet passes advertiser checks in `HARDWARE_REPORT.md`
2. Office policy sets `require_ble: true` and `min_assurance_checkin: HIGH`

## Scope
- Thin foreground service: advertise kiosk nonce + respond to GATT challenge
- Reuse API BLE HMAC already in `attendance/protocol.py`
- Ship as separate APK or feature module — do not block employee check-in MEDIUM path
