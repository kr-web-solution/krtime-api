"""Valkey (Redis-protocol) client for cache / queue / pub-sub."""

from __future__ import annotations

from redis.asyncio import Redis

from app.core.config import get_settings

_client: Redis | None = None


def get_valkey() -> Redis:
    global _client
    if _client is None:
        # Short timeouts so a slow/unreachable Valkey never stalls every API request.
        _client = Redis.from_url(
            get_settings().valkey_url,
            decode_responses=True,
            socket_connect_timeout=0.15,
            socket_timeout=0.15,
            retry_on_timeout=False,
        )
    return _client


async def ping_valkey() -> bool:
    try:
        return bool(await get_valkey().ping())
    except Exception:  # noqa: BLE001
        return False


async def close_valkey() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
