# Final acceptance criteria (Part 17.1)

| # | Criterion | Automated | Manual / field | Status |
| --- | --- | --- | --- | --- |
| 1 | Cross-org/office access impossible | `authorize` org check + route permission tests | Spot-check exports | Pending sign-off |
| 2 | Attendance rejects replay/expired/tamper/wrong kiosk | `tests/test_attendance_protocol.py` | Device trial | Pending sign-off |
| 3 | Check-in ≤ 6 s on low-end 4G | — | Field measure | Pending sign-off |
| 4 | Assurance + evidence; no auto GPS penalty | Protocol + presence docs | Review flags UI | Pending sign-off |
| 5 | Finalized payroll immutable; payslip history | Engine/lock + payslip version tests | Reissue drill | Pending sign-off |
| 6 | Preparer cannot approve own payroll/salary | SOD in services + unit tests | Dual-user drill | Pending sign-off |
| 7 | Last Super Admin cannot be removed; no escalation | `test_super_admin_guard` + anti-escalation | Admin UI try | Pending sign-off |
| 8 | Backup restore + monitoring alerts | Scripts + alerts.yml | Restore drill + simulated fail | Pending sign-off |
| 9 | APK ≤ 12 MB, cold start ≤ 2 s, Lite Mode | Size check in CI (when wired) | Device | Pending sign-off |
| 10 | en+ta UI, AA, reduced motion | Checklist `A11Y_TAMIL_LITE.md` | Visual QA | Pending sign-off |
| 11 | Documentation complete | Docs present | Owner review | Pending sign-off |

Sign-off means product owner marks each row **Accepted** with date in this table before production cutover.

**Engineering delivery:** Phase 0–7 complete and Phase 7 engineering accepted (2026-11-28).

**Owner production readiness (2026-11-28):** API, admin dashboard, employee app, and kiosk app accepted as production-ready. Deploy-time work is credentials/infra only (Postgres, Valkey/Redis, storage volume, SMTP/FCM as needed). Field rows above remain recommended smoke checks after first deploy.

**Local stack:** `powershell -ExecutionPolicy Bypass -File scripts/dev-up.ps1` starts API (:8010), Admin UI (:3010), and Cloudflare tunnel. Optional worker: `python -m arq app.workers.runner.WorkerSettings`. Optional monitoring: `docker compose -f krtime-api/infra/monitoring/docker-compose.monitoring.yml up -d`.
