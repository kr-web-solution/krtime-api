"""Optional FCM HTTP v1 sender. No-ops when credentials are missing."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_cached_token: str | None = None
_cached_token_expiry: float = 0.0


def fcm_configured() -> bool:
    s = get_settings()
    return bool(s.fcm_project_id.strip() and s.fcm_credentials_json.strip())


def _access_token_sync() -> str | None:
    """Mint & cache a Google OAuth token from service-account JSON."""
    global _cached_token, _cached_token_expiry
    now = time.time()
    if _cached_token and now < _cached_token_expiry - 60:
        return _cached_token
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
        _cached_token = creds.token
        _cached_token_expiry = creds.expiry.timestamp() if creds.expiry else now + 3000
        return _cached_token
    except Exception:  # noqa: BLE001
        logger.exception("FCM credential refresh failed")
        return None


async def _access_token() -> str | None:
    return await asyncio.to_thread(_access_token_sync)


async def send_fcm(
    *,
    token: str,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
    priority: str = "high",
    notif_id: str | None = None,
) -> bool:
    """
    Send a WhatsApp-style heads-up push that arrives even when the app is killed.
    Uses android.priority=high so Doze mode delivers immediately.
    """
    if not fcm_configured():
        return False
    # Poller registers local:{androidId} until real FCM is configured — never send those.
    if not token or token.startswith("local:"):
        return False
    access = await _access_token()
    if not access:
        return False
    s = get_settings()
    url = f"https://fcm.googleapis.com/v1/projects/{s.fcm_project_id}/messages:send"
    # Stringify data values (FCM requirement) and include title/body/notif_id for dedupe.
    data_str = {str(k): str(v) for k, v in (data or {}).items()}
    data_str.setdefault("title", title)
    data_str.setdefault("body", body)
    if notif_id:
        data_str["notif_id"] = notif_id
    channel_id = "krtime_alerts" if priority == "high" else "krtime_updates"
    android_notif: dict[str, Any] = {
        "channel_id": channel_id,
        "icon": "ic_stat_krtime",
        "color": "#E11D2E",
        "sound": "default",
        "default_vibrate_timings": True,
        "visibility": "PUBLIC",
        "notification_priority": "PRIORITY_MAX"
        if priority == "high"
        else "PRIORITY_DEFAULT",
    }
    if notif_id:
        android_notif["tag"] = notif_id
    payload = {
        "message": {
            "token": token,
            "notification": {"title": title, "body": body},
            "data": data_str,
            "android": {
                "priority": "high" if priority == "high" else "normal",
                "ttl": "86400s",
                "notification": android_notif,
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
