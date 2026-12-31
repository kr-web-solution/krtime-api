"""KRTime API entrypoint — Phase 7 hardening / go-live."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from sqlalchemy import text
from starlette.responses import Response

from app.core.config import get_settings
from app.core.database import SessionLocal, engine
from app.core.logging import configure_logging
from app.core.middleware import (
    RateLimitMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
)
from app.core.valkey import close_valkey, ping_valkey
from app.modules.presence import service as presence_service

_log = logging.getLogger("krtime.presence.jobs")
from app.modules.attendance.me_router import router as me_router
from app.modules.attendance.router import router as attendance_router
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.consent.router import router as consent_router
from app.modules.devices.router import router as devices_router
from app.modules.employees.router import router as employees_router
from app.modules.holidays.router import router as holidays_router
from app.modules.kiosks.router import router as kiosks_router
from app.modules.leave.router import router as leave_router
from app.modules.loans.router import reimb_router
from app.modules.loans.router import router as loans_router
from app.modules.notifications.router import router as notifications_router
from app.modules.organizations.router import router as organizations_router
from app.modules.payroll.router import router as payroll_router
from app.modules.payslips.router import router as payslips_router
from app.modules.presence.router import router as presence_router
from app.modules.rbac.router import router as rbac_router
from app.modules.rbac.service import sync_permission_catalog
from app.modules.users.router import router as users_router
from app.modules.regularization.router import ot_router
from app.modules.regularization.router import router as regularization_router
from app.modules.reports.router import router as reports_router
from app.modules.salary.router import router as salary_router
from app.modules.settings.router import router as settings_router
from app.modules.shifts.router import router as shifts_router
from app.modules.trusted_devices.router import router as trusted_devices_router
from app.modules.screens.router import router as screens_router
from app.modules.breaks.router import router as breaks_router
from app.modules.roster.router import router as roster_router
from app.modules.tasks.router import router as tasks_router
from app.modules.tips.router import router as tips_router
from app.modules.wages.router import router as wages_router
from app.modules.industry.router import router as industry_router
from app.modules.billing.router import router as billing_router
from app.modules.billing.router import wa_router as whatsapp_router

REQUESTS = Counter("krtime_http_requests_total", "HTTP requests", ["path"])


async def _presence_background_loop(stop: asyncio.Event) -> None:
    """Every 15s: promote exits + mark OFFLINE / HEARTBEAT_MISSED (Valkey publish)."""
    while not stop.is_set():
        try:
            async with SessionLocal() as db:
                promoted = await presence_service.promote_exits(db)
                missed = await presence_service.scan_missed_heartbeats(db)
                if promoted or missed:
                    _log.info(
                        "presence jobs: promoted=%s heartbeat_missed=%s",
                        promoted,
                        missed,
                    )
        except Exception:  # noqa: BLE001
            _log.exception("presence background job failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=15.0)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    async with SessionLocal() as db:
        try:
            await sync_permission_catalog(db)
        except Exception:  # noqa: BLE001
            # DB may be empty before migrations
            pass
        try:
            # Rebuild Valkey live presence from active Postgres sessions (boot hydrate).
            from sqlalchemy import select

            from app.models import PresenceSession

            org_ids = (
                await db.scalars(
                    select(PresenceSession.organization_id)
                    .where(
                        PresenceSession.monitoring_active.is_(True),
                        PresenceSession.state != "SESSION_CLOSED",
                    )
                    .distinct()
                )
            ).all()
            for oid in org_ids:
                n = await presence_service.hydrate_org_live(db, organization_id=oid)
                if n:
                    _log.info("presence live hydrate org=%s sessions=%s", oid, n)
        except Exception:  # noqa: BLE001
            _log.exception("presence live hydrate on startup failed")
    stop = asyncio.Event()
    job = asyncio.create_task(_presence_background_loop(stop), name="presence-jobs")
    try:
        yield
    finally:
        stop.set()
        job.cancel()
        try:
            await job
        except asyncio.CancelledError:
            pass
        await close_valkey()
        await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    is_prod = settings.app_env.lower() in {"production", "prod", "staging"}
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
    )
    # Last added = outermost. Order: CORS → rate limit → security headers → request id.
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RateLimitMiddleware, limit=120, window_seconds=60)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth_router)
    app.include_router(organizations_router)
    app.include_router(employees_router)
    app.include_router(users_router)
    app.include_router(rbac_router)
    app.include_router(audit_router)
    app.include_router(consent_router)
    app.include_router(devices_router)
    app.include_router(trusted_devices_router)
    app.include_router(kiosks_router)
    app.include_router(attendance_router)
    app.include_router(presence_router)
    app.include_router(shifts_router)
    app.include_router(holidays_router)
    app.include_router(leave_router)
    app.include_router(regularization_router)
    app.include_router(ot_router)
    app.include_router(notifications_router)
    app.include_router(salary_router)
    app.include_router(payroll_router)
    app.include_router(loans_router)
    app.include_router(reimb_router)
    app.include_router(payslips_router)
    app.include_router(reports_router)
    app.include_router(settings_router)
    app.include_router(me_router)
    app.include_router(screens_router)
    app.include_router(breaks_router)
    app.include_router(roster_router)
    app.include_router(tasks_router)
    app.include_router(tips_router)
    app.include_router(wages_router)
    app.include_router(industry_router)
    app.include_router(billing_router)
    app.include_router(whatsapp_router)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        REQUESTS.labels(path="/health/live").inc()
        return {"status": "ok", "product": settings.app_name}

    live.__permission__ = "public"  # type: ignore[attr-defined]

    @app.get("/api/v1/health")
    async def api_health() -> dict[str, str]:
        """Alias used by local smoke checks / load balancers expecting /api/v1/health."""
        REQUESTS.labels(path="/api/v1/health").inc()
        return {"status": "ok", "product": settings.app_name}

    api_health.__permission__ = "public"  # type: ignore[attr-defined]

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        REQUESTS.labels(path="/health/ready").inc()
        db_ok = False
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
                db_ok = True
        except Exception:  # noqa: BLE001
            db_ok = False
        cache_ok = await ping_valkey()
        status = "ok" if db_ok and cache_ok else "degraded"
        code = 200 if status == "ok" else 503
        return JSONResponse(
            status_code=code,
            content={
                "status": status,
                "database": db_ok,
                "valkey": cache_ok,
                "product": settings.app_name,
                "version": settings.app_version,
            },
        )

    ready.__permission__ = "public"  # type: ignore[attr-defined]

    @app.get("/metrics")
    async def metrics(
        authorization: str | None = Header(default=None),
    ) -> Response:
        """Prometheus scrape. In production require METRICS_TOKEN (and Traefik basic-auth)."""
        if is_prod:
            expected = (settings.metrics_token or "").strip()
            if not expected:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Metrics disabled (set METRICS_TOKEN)",
                )
            token = ""
            if authorization and authorization.lower().startswith("bearer "):
                token = authorization[7:].strip()
            if token != expected:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Unauthorized",
                )
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    metrics.__permission__ = "public"  # type: ignore[attr-defined]

    return app


app = create_app()
