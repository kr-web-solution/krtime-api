"""Optional FCM HTTP v1 sender. No-ops when credentials are missing."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def fcm_configured() -> bool:
    s = get_settings()
    return bool(s.fcm_project_id.strip() and s.fcm_credentials_json.strip())


def _access_token() -> str | None:
    """Mint a Google OAuth token from service-account JSON (lazy import)."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account
    except ImportError:
        logger.warning("google-auth not installed — FCM disabled")
        return None
    s = get_settings()
    try:
        info = json.loads(s.fcm_credentials_json)
        creds = service_account.Credentials.from_service_account_info(
            info,
            scopes=["https://www.googleapis.com/auth/firebase.messaging"],
        )
        creds.refresh(Request())
        return creds.token
    except Exception:  # noqa: BLE001
        logger.exception("FCM credential refresh failed")
        return None


async def send_fcm(
    *,
    token: str,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
    priority: str = "high",
) -> bool:
    """
    Send a WhatsApp/COC-style heads-up push.
    priority=high → Android heads-up (Clash-like alert).
    """
    if not fcm_configured():
        return False
    # Poller registers local:{androidId} until real FCM is configured — never send those.
    if not token or token.startswith("local:"):
        return False
    access = _access_token()
    if not access:
        return False
    s = get_settings()
    url = f"https://fcm.googleapis.com/v1/projects/{s.fcm_project_id}/messages:send"
    # Stringify data values (FCM requirement)
    data_str = {str(k): str(v) for k, v in (data or {}).items()}
    payload = {
        "message": {
            "token": token,
            "notification": {"title": title, "body": body},
            "data": data_str,
            "android": {
                "priority": priority,
                "notification": {
                    "channel_id": "krtime_alerts" if priority == "high" else "krtime_updates",
                    "sound": "default",
                    "default_vibrate_timings": True,
                    "notification_priority": "PRIORITY_MAX"
                    if priority == "high"
                    else "PRIORITY_DEFAULT",
                },
            },
        }
    }
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            res = await client.post(
                url,
                headers={"Authorization": f"Bearer {access}", "Content-Type": "application/json"},
                json=payload,
            )
        if res.status_code >= 400:
            logger.warning("FCM send failed %s %s", res.status_code, res.text[:200])
            return False
        return True
    except Exception:  # noqa: BLE001
        logger.exception("FCM send error")
        return False
