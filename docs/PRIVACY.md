# Privacy — KRTime

**Important:** Legal wording for DPDP Act (India), labour, and payroll law **must be reviewed by a qualified professional**. This document describes product behaviour only.

## Purposes

| Data | Purpose |
| --- | --- |
| Identity / employment | HR administration |
| Attendance evidence | Verify presence at office |
| Presence geofence events | Optional monitoring during open sessions only |
| Payroll / bank | Salary payment |
| Device keys | Bind attendance to enrolled device |

## Consent

- Current notice version stored in `consent_notices`; acceptance in `consent_records`.
- Attendance and presence features require accepted notice.
- Presence monitoring requires office policy flag **and** monitoring consent.

## Retention

| Class | Default |
| --- | --- |
| Presence events | 60 days |
| Attendance attempts | 180 days |
| Audit logs | Indefinite |
| Payslip PDFs | Indefinite (versioned) |

Retention purge jobs: CLI until ARQ worker is always-on.

## Employee rights (product)

- View own attendance, leave, payslips, presence transparency.
- Export procedures: admin reports + payslip download.
- Deletion / offboarding: employment status + device revoke; full erasure is a documented ops procedure (legal hold may apply).

## Logging

App logs must not contain passwords, tokens, or full PII values. Audit log is separate and hash-chained.
