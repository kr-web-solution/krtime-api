"""Every route must declare a permission or be public."""

from __future__ import annotations

from app.main import create_app


def test_all_routes_declare_permission_or_public() -> None:
    app = create_app()
    missing: list[str] = []
    for route in app.routes:
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None:
            continue
        path = getattr(route, "path", "")
        if path.startswith("/docs") or path.startswith("/openapi") or path.startswith("/redoc"):
            continue
        perm = getattr(endpoint, "__permission__", None)
        # Dependencies may wrap require() — also check dependency callables
        dependant = getattr(route, "dependant", None)
        if perm is None and dependant is not None:
            for dep in dependant.dependencies:
                call = getattr(dep, "call", None)
                if call is not None and hasattr(call, "__permission__"):
                    perm = call.__permission__
                    break
                # require() returns nested dependency
                if call is not None and call.__name__ == "_dep" and hasattr(call, "__permission__"):
                    perm = call.__permission__
                    break
        if perm is None and path in {"/health/live", "/health/ready", "/metrics"}:
            continue
        if perm is None and path.startswith("/api/v1/auth"):
            # login/refresh/logout marked public; me/change-password use get_current_user
            name = getattr(endpoint, "__name__", "")
            if name in {"me", "change_password"}:
                continue
        if perm in {"public", "authenticated"}:
            continue
        if perm is None:
            methods = ",".join(sorted(getattr(route, "methods", []) or []))
            missing.append(f"{methods} {path}")
    assert missing == [], f"Routes missing permission declaration: {missing}"
