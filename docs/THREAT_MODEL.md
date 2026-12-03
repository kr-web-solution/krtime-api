# Threat model — KRTime

Legal / compliance wording must be reviewed by a qualified professional. This is an engineering threat model, not a legal assessment.

## Assets

- Attendance evidence (QR/BLE/GPS/signatures)
- Payroll amounts and bank details (encrypted at rest)
- Payslip PDFs and verification codes
- Refresh tokens / JWT signing keys / kiosk secrets
- Audit log integrity (hash chain)

## Actors

| Actor | Capability |
| --- | --- |
| Employee | Own device; may share phone or root it |
| Malicious coworker | Screenshot QR; relay challenge |
| Stolen kiosk | Physical access to tablet |
| Stolen refresh token | Session until rotation/reuse detection |
| Malicious admin | Privileged HR/payroll actions |
| External attacker | Internet-facing API/web |

## Threats and mitigations

| Threat | Mitigation |
| --- | --- |
| QR screenshot relay | Short QR window + BLE proximity + device signature + GPS; assurance level recorded |
| Shared / rooted / mock-location phone | Flags on evidence; no automatic payroll penalty; device approval |
| Kiosk theft | Remote revoke wipes secret; heartbeat offline alert |
| Stolen refresh token | Rotation + family reuse detection; logout-all; HttpOnly cookies for web |
| Malicious admin / payroll tampering | SOD (preparer≠approve); finalized lock; payslip versioning; audit hash chain |
| SQL injection | Parameterized SQLAlchemy only |
| IDOR / cross-org | `authorize` + org filter on every query; RLS defence-in-depth |
| Brute-force login | Valkey rate limits (email/IP) |
| API abuse | General rate limit middleware; Traefik limits in prod |
| Dependency compromise | Pinned requirements; `pip-audit` / `npm audit` in CI |

## Residual risks (accepted for v1)

- Without BLE hardware, MEDIUM assurance is allowed (flagged).
- Check-in ≤ 6 s on 4G is a field measurement — automated CI cannot fully prove it.
- WeasyPrint system libraries required on Linux VPS for preferred PDF path.
