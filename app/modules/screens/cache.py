"""Valkey short-TTL screen payload cache + invalidate helpers."""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from app.core.valkey import get_valkey

_log = logging.getLogger("krtime.screens.cache")

DEFAULT_TTL = 15


def _key(org_id: UUID, screen: str, scope: str) -> str:
    return f"screen:cache:{org_id}:{screen}:{scope}"


async def get_cached(org_id: UUID, screen: str, scope: str) -> dict[str, Any] | None:
    try:
        raw = await get_valkey().get(_key(org_id, screen, scope))
        if not raw:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


async def set_cached(
    org_id: UUID,
    screen: str,
    scope: str,
    payload: dict[str, Any],
    *,
    ttl: int = DEFAULT_TTL,
) -> None:
    try:
        await get_valkey().set(
            _key(org_id, screen, scope),
            json.dumps(payload, default=str),
            ex=max(1, ttl),
        )
    except Exception:  # noqa: BLE001
        _log.debug("screen cache set failed", exc_info=True)


async def invalidate(org_id: UUID, *screens: str) -> None:
    """Delete cached payloads for org. Empty screens = all screen caches for org."""
    try:
        vk = get_valkey()
        if not screens:
            pattern = f"screen:cache:{org_id}:*"
        else:
            for screen in screens:
                pattern = f"screen:cache:{org_id}:{screen}:*"
                async for key in vk.scan_iter(match=pattern, count=100):
                    await vk.delete(key)
            return
        async for key in vk.scan_iter(match=pattern, count=200):
            await vk.delete(key)
    except Exception:  # noqa: BLE001
        _log.debug("screen cache invalidate failed", exc_info=True)


async def publish_screen_refresh(org_id: UUID, screen: str) -> None:
    """Notify SSE/subscribers that a screen should refetch."""
    try:
        await get_valkey().publish(
            f"screen:refresh:{org_id}",
            json.dumps({"screen": screen}),
        )
    except Exception:  # noqa: BLE001
        pass
