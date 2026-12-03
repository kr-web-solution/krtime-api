"""Security headers and request id on responses."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_health_has_security_headers_and_request_id() -> None:
    client = TestClient(create_app())
    res = client.get("/health/live")
    assert res.status_code == 200
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "DENY"
    assert "X-Request-Id" in res.headers


def test_request_id_echo() -> None:
    client = TestClient(create_app())
    rid = "test-req-123"
    res = client.get("/health/live", headers={"X-Request-Id": rid})
    assert res.headers.get("X-Request-Id") == rid
