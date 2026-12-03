"""Security headers, request id, and API rate limiting."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.valkey import get_valkey

# Paths exempt from general API rate limit (health + public metrics stay internal).
_RATE_EXEMPT = {
    "/health/live",
    "/health/ready",
    "/api/v1/health",
    "/metrics",
    "/openapi.json",
    "/docs",
    "/redoc",
}


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        rid = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        )
        # HSTS only meaningful behind TLS; set when not local
        host = request.url.hostname or ""
        if host not in {"localhost", "127.0.0.1"}:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Per-IP sliding window via Valkey. Auth endpoints stay stricter in auth.service."""

    def __init__(self, app, *, limit: int = 120, window_seconds: int = 60) -> None:
        super().__init__(app)
        self.limit = limit
        self.window = window_seconds

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        path = request.url.path
        if path in _RATE_EXEMPT or path.startswith("/api/v1/payslips/verify/"):
            return await call_next(request)
        ip = request.client.host if request.client else "unknown"
        key = f"rl:api:{ip}:{int(time.time() // self.window)}"
        try:
            r = get_valkey()

            async def _bump() -> int:
                count = await r.incr(key)
                if count == 1:
                    await r.expire(key, self.window + 1)
                return int(count)

            # Fail open quickly — never wait on Valkey for normal request path.
            count = await asyncio.wait_for(_bump(), timeout=0.12)
            if count > self.limit:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded"},
                    headers={"Retry-After": str(self.window)},
                )
        except Exception:  # noqa: BLE001
            # Fail open if Valkey is down/slow (health already reports degraded).
            pass
        return await call_next(request)
