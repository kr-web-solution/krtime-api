"""
Locust load profile — Part 17 Phase 7 gate.

Targets:
  - 100 concurrent users browsing health/auth-ish paths
  - Check-in burst of 50 within 60 s (challenge create stub rate)

Usage:
  locust -f infra/load/locustfile.py --host https://api.example.com
  # headless: locust -f infra/load/locustfile.py --host http://127.0.0.1:8010 \
  #   --users 100 --spawn-rate 20 --run-time 3m --headless
"""

from __future__ import annotations

from locust import HttpUser, between, task


class KRTimeUser(HttpUser):
    wait_time = between(0.2, 1.5)

    @task(5)
    def health_live(self) -> None:
        self.client.get("/health/live")

    @task(2)
    def health_ready(self) -> None:
        self.client.get("/health/ready")

    @task(1)
    def openapi(self) -> None:
        self.client.get("/openapi.json")


class CheckInBurstUser(HttpUser):
    """Simulate bursty challenge traffic (auth required in real runs)."""

    wait_time = between(0.05, 0.2)
    weight = 0  # enable via --tags burst or class selection

    @task
    def challenge_unauth_expect_401(self) -> None:
        self.client.post(
            "/api/v1/attendance/challenges",
            json={},
            name="/attendance/challenges [unauth]",
        )
