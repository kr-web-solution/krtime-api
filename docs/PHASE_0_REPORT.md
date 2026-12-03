# Phase 0 Report — KRTime Foundations

## 1. Summary

Greenfield rebuild of **KRTime** per the master prompt. Old AttendGuard/Flutter/face stack removed; remote Postgres `public` schema wiped empty. Scaffolded as **four separate folders/repos** (`krtime-api`, `krtime-admin-ui`, `krtime-employee-app`, `krtime-kiosk-app`), each with its own `.env` / `.env.example` / `.env.production`. Async FastAPI, Next.js shell (en/ta + theme), Kotlin employee + kiosk (Lite Mode + BLE diagnostic), Docker Compose under the API repo, per-repo CI stubs, and docs.

## 2. Delivered vs spec

- [x] Repo structure (Part 3)
- [x] Docker Compose dev (+ prod stub)
- [x] Design tokens (`packages/design-tokens/tokens.json`) wired to Tailwind + Compose
- [x] Next.js shell with theme + i18n (en/ta) + login placeholder
- [x] Android employee skeleton + Lite Mode Auto/Full/Lite
- [x] Android kiosk hardware diagnostic (BLE advertiser smoke)
- [x] CI workflow stubs
- [x] Docs: ARCHITECTURE, DECISIONS, RUNBOOK, PERFORMANCE, HARDWARE_REPORT
- [ ] Real-device BLE results recorded (awaits office tablet — template ready)
- [ ] Measured APK size / cold start / web bundle (scaffold only)

## 3. Decisions

Logged in `docs/DECISIONS.md` (product name, wipe, async stack, Kotlin, Valkey, locale defaults).

## 4. Test results

- API: `pytest` — **1 passed** (health live) on Python 3.12.
- API: `ruff check` — clean after import sort fix.
- Web: `npm run build` — **success** (en + ta SSG).
- Android: open in Android Studio; assembleDebug when SDK/wrapper available.
- Cross-tenant / auth tests: N/A (Phase 1).

## 5. Performance numbers

- Web `[locale]` First Load JS ≈ **123 kB** (shared 105 kB) — under 180 KB gzip budget once compressed.
- APK / cold start: not measured yet — see `docs/PERFORMANCE.md`.

## 6. Known issues and risks

- Remote DB credentials remain in `.env` for continuity; rotate for production.
- Kiosk adaptive icons are color-only placeholders.
- Gradle wrapper not vendored; first Android open uses Android Studio wrapper generation.
- Hardware gate incomplete until a physical tablet runs the diagnostic.
- Web Dockerfile expects monorepo root as build context.

## 7. How to run and verify

See `docs/RUNBOOK.md`. Quick checks:

```bash
docker compose -f infra/docker/compose.dev.yml up --build
curl http://localhost:8010/health/live
# open http://localhost:3010/en and /ta ; toggle theme
```

## 8. Questions for you

1. Confirm Phase 0 accepted so Phase 1 (org/auth/RBAC/employees) can start.
2. When can we run the kiosk diagnostic on a real office tablet?
