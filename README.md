# KRTime — Smart Attendance + HRMS

Three deployables (v1):

| Folder | Purpose |
| --- | --- |
| `krtime-api` | FastAPI backend |
| `krtime-admin-ui` | Next.js web — Org Admin, Office Admin, and **browser kiosk display** |
| `krtime-employee-app` | Android employee app (check-in/out, leave, payslips) |

Offices use a browser tablet (Chrome/Edge kiosk mode) for rotating QR; employees check in via the phone app at **MEDIUM** assurance (QR + GPS + device signature). A BLE HIGH Android agent remains a future optional add-on — see `docs/DECISIONS.md`.

Docs: `docs/ARCHITECTURE.md`, `docs/RUNBOOK.md`, `docs/DECISIONS.md`, `docs/PERMISSIONS.md`, `docs/ATTENDANCE_PROTOCOL.md`, `docs/THREAT_MODEL.md`, `docs/PRIVACY.md`, `docs/ACCEPTANCE_17_1.md`, `docs/SMOKE_CHECKLIST.md`, phase reports.

Quick start: see `docs/RUNBOOK.md`.
