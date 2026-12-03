# KRTime smoke checklist

Run after authz / attendance changes. Expect ~10–15 minutes.

## Prereqs

- [ ] API up (`uvicorn` or compose) — `/health/ready` returns ready
- [ ] Admin UI on `:3010` (or deployed URL)
- [ ] Employee app pointed at API (`API_BASE_URL` in `.env`)
- [ ] Seeded admin + employee (or bootstrap admin)

## 1. Login

| Step | Surface | Expect |
| --- | --- | --- |
| 1.1 | Admin UI → login | Dashboard loads (no forever spinner) |
| 1.2 | Employee app → login | Home screen; token survives app restart |
| 1.3 | Wrong password | Clear error; no stuck loader |

## 2. Browser kiosk QR

| Step | Surface | Expect |
| --- | --- | --- |
| 2.1 | Admin → open office kiosk page | Rotating QR + countdown |
| 2.2 | Wait past expiry | QR refreshes; heartbeat OK |

## 3. Check-in / check-out (MEDIUM)

| Step | Surface | Expect |
| --- | --- | --- |
| 3.1 | Employee → allow Location (+ Camera) | GPS fields fill from device |
| 3.2 | Scan QR **or** paste payload | Payload appears in field |
| 3.3 | Check in | Success “Checked in ✓”; session OPEN in admin live |
| 3.4 | Check out | Success “Checked out ✓”; session closed |

## 4. Leave (employee OWN)

| Step | Surface | Expect |
| --- | --- | --- |
| 4.1 | Employee / API `GET /api/v1/leave/balances` | **200**, not 403 |
| 4.2 | Create leave request | **201**; appears in own list only |
| 4.3 | Office Admin leave list | Only their office employees |

## 5. Payslip

| Step | Surface | Expect |
| --- | --- | --- |
| 5.1 | Employee → Payslips refresh | List or empty OK; loader clears on error |
| 5.2 | Email payslip (admin) | Status `not_configured` until SMTP exists — **not** “queued” |

## 6. Scope leak spot-checks (Office Admin)

| Step | Expect |
| --- | --- |
| 6.1 `GET /attendance/sessions` | Only sessions for scoped offices |
| 6.2 `GET /presence/live` | Same |
| 6.3 `GET /devices` | Same |

## 7. Prod hardening (deploy env)

| Step | Expect |
| --- | --- |
| 7.1 `/docs` with `APP_ENV=production` | 404 |
| 7.2 `/metrics` without token / basic-auth | 401/404 |
| 7.3 `/metrics` with `Authorization: Bearer $METRICS_TOKEN` | Prometheus text |

## Sign-off

| Role | Name | Date | Pass? |
| --- | --- | --- | --- |
| Engineering | | | |
| Owner / QA | | | |
