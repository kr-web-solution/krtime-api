# KRTime client demo script

Keep API on the phone LAN: `http://192.168.1.3:8010`  
Admin UI: `http://localhost:3010` (or LAN IP)  
Employee APK: phone or emulator (`10.0.2.2:8010` for emulator).

## Cast / dual screen

1. Admin browser on laptop (People + Trusted devices + Presence tabs ready).
2. Employee phone on second camera / screen share.

## Path (≈8–10 minutes)

### 1. Create employee (Super Admin)

1. Login as Super Admin.
2. **People → Add person**
   - Name, email (this is the login username), strong temp password
   - Role: Worker · Primary office: demo office
3. Click **Create**. Note email + temp password for the phone.

### 2. Employee onboarding (phone)

1. Open KRTime Employee → sign in with email + temp password.
2. Change password if prompted.
3. Wizard (do not skip):
   - Allow **Camera**
   - Capture face selfie → **Face verification (demo)** enroll
   - Allow **Location**
   - App submits trusted-device request
   - Allow **Notifications**
   - Screen shows **Waiting for admin approval**

### 3. Approve device (admin)

1. Open **Trusted devices** (auto-refreshes ~7s).
2. Pending row shows employee name + email + device label.
3. Click **Approve**.
4. Phone unlocks full dashboard within a few seconds.

### 4. Check-in (phone)

1. Tap **Check in**.
2. Wizard: GPS → scan office QR (kiosk display) → face capture → Submit.
3. Success starts **1-minute presence heartbeat**.
4. Home shows **Monitoring** chip with last ping.

### 5. Presence / geofence (admin)

1. Open **Presence** — live map pin + employee name + last lat/lng.
2. Walk outside the office radius (or spoof GPS outside for lab demo).
3. Within the next heartbeat, **OUTSIDE geofence** alert appears in red.
4. Dashboard home strip also shows open geofence count.
5. Click **Dismiss** after explaining alerts never auto-penalize.

### 6. Checkout + revoke polish (optional)

1. Phone: **Check out** (same GPS → QR → face).
2. Monitoring stops; Presence session clears.
3. Show **Revoke** on Trusted devices / **Delete** on People if asked about lifecycle.

## Talking points

- Login is email + password from People (not a separate username).
- Face is labeled **demo** — prototype matcher, not bank-grade biometrics.
- Trusted device is one phone per worker; admin must approve before check-in.
- Presence is consent-scoped, office-monitoring, GPS every 60s while checked in.
