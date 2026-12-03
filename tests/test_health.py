"""Phase 0 health endpoint smoke tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_live() -> None:
    client = TestClient(create_app())
    res = client.get("/health/live")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["product"] == "KRTime"
