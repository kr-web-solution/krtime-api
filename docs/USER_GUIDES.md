# User guides — KRTime

## Admin / HR

1. **Login** at the admin web app (en/ta).
2. **Offices & employees** — create offices, geofence, employees, departments.
3. **Kiosks** — create provisioning code; tablet completes provision; monitor heartbeat.
4. **Devices** — issue enrollment codes; approve devices.
5. **Leave / regularization** — approve from HR desk.
6. **Payroll** — create period → prepare run → calculate (dry-run first) → review → approve (different user) → finalize → bank CSV → payslips bulk generate.
7. **Payslips** — download / email queue / reissue with reason; public verify link on slip.

## Employee (Android)

1. Login → accept consent → enroll device (Keystore).
2. Check-in/out via kiosk QR (+ BLE/GPS/biometric per office policy).
3. Leave & regularization requests; notifications.
4. Payslips list → open PDF; presence transparency when monitoring is on.
5. Settings: language, motion Auto/Full/Lite, data saver.

## Kiosk operator

1. Provision with admin code; pin as lock-task.
2. Display shows rotating QR, clock, online/BLE chip.
3. Long-press + PIN for diagnostics / re-provision.
4. Offline mode: QR still rotates; server rejects unverifiable completions.
