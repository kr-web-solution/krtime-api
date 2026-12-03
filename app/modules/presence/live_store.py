"""Valkey hot layer for live presence (Net/GPS/coords) + org pub/sub."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from redis.asyncio import Redis

from app.core.config import get_settings

_log = logging.getLogger("krtime.presence.live")

LIVE_TTL_SECONDS = 18 * 3600
_live_client: Redis | None = None


def _client() -> Redis:
    """Dedicated Valkey client for presence (longer timeouts than API rate-limit client)."""
    global _live_client
    if _live_client is None:
        _live_client = Redis.from_url(
            get_settings().valkey_url,
            decode_responses=True,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
            retry_on_timeout=True,
        )
    return _live_client


def live_key(org_id: UUID | str, presence_session_id: UUID | str) -> str:
    return f"presence:live:{org_id}:{presence_session_id}"


def open_key(org_id: UUID | str) -> str:
    return f"presence:open:{org_id}"


def att_key(attendance_session_id: UUID | str) -> str:
    return f"presence:att:{attendance_session_id}"


def channel(org_id: UUID | str) -> str:
    return f"presence:org:{org_id}"


def _str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return f"{v:.8f}".rstrip("0").rstrip(".")
    return str(v)


def _parse_float(raw: str | None) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _parse_int(raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def hash_to_dict(data: dict[str, str]) -> dict[str, Any]:
    if not data:
        return {}
    return {
        "presence_session_id": data.get("presence_session_id") or None,
        "attendance_session_id": data.get("attendance_session_id") or None,
        "employee_id": data.get("employee_id") or None,
        "office_id": data.get("office_id") or None,
        "organization_id": data.get("organization_id") or None,
        "state": data.get("state") or None,
        "monitoring_active": data.get("monitoring_active") == "1",
        "signal": data.get("signal") or None,
        "net": data.get("net") or None,
        "gps": data.get("gps") or None,
        "lat": _parse_float(data.get("lat")),
        "lng": _parse_float(data.get("lng")),
        "accuracy_m": _parse_float(data.get("accuracy_m")),
        "distance_m": _parse_float(data.get("distance_m")),
        "last_event_at": data.get("last_event_at") or None,
        "last_event_type": data.get("last_event_type") or None,
        "stale_seconds": _parse_int(data.get("stale_seconds")),
        "updated_at": data.get("updated_at") or None,
    }


async def upsert_live(fields: dict[str, Any]) -> bool:
    """Write live snapshot + open index + publish patch. Fail-open on Valkey errors."""
    org_id = fields.get("organization_id")
    presence_id = fields.get("presence_session_id")
    attendance_id = fields.get("attendance_session_id")
    if not org_id or not presence_id:
        return False
    now = datetime.now(UTC).isoformat()
    payload = {
        "presence_session_id": _str(presence_id),
        "attendance_session_id": _str(attendance_id),
        "employee_id": _str(fields.get("employee_id")),
        "office_id": _str(fields.get("office_id")),
        "organization_id": _str(org_id),
        "state": _str(fields.get("state")),
        "monitoring_active": _str(bool(fields.get("monitoring_active", True))),
        "signal": _str(fields.get("signal")),
        "net": _str(fields.get("net")),
        "gps": _str(fields.get("gps")),
        "lat": _str(fields.get("lat")),
        "lng": _str(fields.get("lng")),
        "accuracy_m": _str(fields.get("accuracy_m")),
        "distance_m": _str(fields.get("distance_m")),
        "last_event_at": _str(fields.get("last_event_at")),
        "last_event_type": _str(fields.get("last_event_type")),
        "stale_seconds": _str(fields.get("stale_seconds")),
        "updated_at": now,
    }
    try:
        r = _client()
        key = live_key(org_id, presence_id)
        pipe = r.pipeline(transaction=False)
        pipe.hset(key, mapping=payload)
        pipe.expire(key, LIVE_TTL_SECONDS)
        pipe.sadd(open_key(org_id), str(presence_id))
        if attendance_id:
            akey = att_key(attendance_id)
            pipe.set(akey, str(presence_id), ex=LIVE_TTL_SECONDS)
        patch = {**hash_to_dict(payload), "type": "presence"}
        pipe.publish(channel(org_id), json.dumps(patch, separators=(",", ":")))
        await pipe.execute()
        return True
    except Exception:  # noqa: BLE001
        _log.warning("valkey upsert_live failed", exc_info=True)
        return False


async def remove_live(
    *,
    organization_id: UUID | str,
    presence_session_id: UUID | str | None = None,
    attendance_session_id: UUID | str | None = None,
) -> None:
    try:
        r = _client()
        pid = str(presence_session_id) if presence_session_id else None
        if not pid and attendance_session_id:
            pid = await r.get(att_key(attendance_session_id))
        pipe = r.pipeline(transaction=False)
        if pid:
            pipe.delete(live_key(organization_id, pid))
            pipe.srem(open_key(organization_id), pid)
        if attendance_session_id:
            pipe.delete(att_key(attendance_session_id))
        patch = {
            "type": "presence_removed",
            "presence_session_id": pid,
            "attendance_session_id": str(attendance_session_id) if attendance_session_id else None,
            "organization_id": str(organization_id),
        }
        pipe.publish(channel(organization_id), json.dumps(patch, separators=(",", ":")))
        await pipe.execute()
    except Exception:  # noqa: BLE001
        _log.warning("valkey remove_live failed", exc_info=True)


async def get_live(
    organization_id: UUID | str, presence_session_id: UUID | str
) -> dict[str, Any] | None:
    try:
        data = await _client().hgetall(live_key(organization_id, presence_session_id))
        return hash_to_dict(data) if data else None
    except Exception:  # noqa: BLE001
        return None


async def get_live_by_attendance(
    organization_id: UUID | str, attendance_session_id: UUID | str
) -> dict[str, Any] | None:
    try:
        r = _client()
        pid = await r.get(att_key(attendance_session_id))
        if not pid:
            return None
        return await get_live(organization_id, pid)
    except Exception:  # noqa: BLE001
        return None


async def list_live(
    organization_id: UUID | str, *, office_id: UUID | str | None = None
) -> list[dict[str, Any]]:
    try:
        r = _client()
        ids = await r.smembers(open_key(organization_id))
        if not ids:
            return []
        out: list[dict[str, Any]] = []
        for pid in ids:
            row = await get_live(organization_id, pid)
            if not row:
                continue
            if office_id and row.get("office_id") != str(office_id):
                continue
            out.append(row)
        return out
    except Exception:  # noqa: BLE001
        return []


async def open_set_empty(organization_id: UUID | str) -> bool:
    try:
        n = await _client().scard(open_key(organization_id))
        return int(n or 0) == 0
    except Exception:  # noqa: BLE001
        return True


def pubsub_client() -> Redis:
    """Dedicated client for blocking pub/sub (no short socket timeout)."""
    return Redis.from_url(
        get_settings().valkey_url,
        decode_responses=True,
        socket_connect_timeout=2.0,
        socket_timeout=None,
        retry_on_timeout=True,
    )
