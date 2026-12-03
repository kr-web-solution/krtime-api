"""Resolve Google Maps share links to lat/lng (no Google API key)."""

from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

import httpx

# Prefer exact place pin (!3d lat !4d lng) over map camera (@lat,lng)
_RE_PLACE_PIN = re.compile(r"!3d(-?\d+\.?\d*)!4d(-?\d+\.?\d*)")
_RE_AT = re.compile(r"@(-?\d+\.?\d*),\s*(-?\d+\.?\d*)")
_RE_Q = re.compile(
    r"[?&](?:q|query)=(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)", re.I
)
_RE_LL = re.compile(r"[?&]ll=(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)", re.I)
_RE_DEST = re.compile(
    r"[?&](?:destination|daddr)=(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)", re.I
)
_RE_CENTER = re.compile(
    r"[?&]center=(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)", re.I
)
_RE_PLACE_NAME = re.compile(r"/maps/place/([^/@]+)")
_RE_HTML_3D4D = re.compile(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)")
_RE_HTML_AT = re.compile(r"@(-?\d+\.\d+),(-?\d+\.\d+)")

_ALLOWED_HOSTS = {
    "maps.app.goo.gl",
    "goo.gl",
    "maps.google.com",
    "www.google.com",
    "google.com",
    "www.google.co.in",
    "google.co.in",
}

_SHORTENER_HOSTS = {"maps.app.goo.gl", "goo.gl"}

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _host_allowed(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return host in _ALLOWED_HOSTS


def _is_shortener(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return host in _SHORTENER_HOSTS


def extract_coords(url: str) -> tuple[float, float] | None:
    decoded = unquote(url)
    for pattern in (_RE_PLACE_PIN, _RE_AT, _RE_Q, _RE_LL, _RE_DEST, _RE_CENTER):
        m = pattern.search(decoded)
        if m:
            lat, lng = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    return None


def extract_coords_from_html(html: str) -> tuple[float, float] | None:
    for pattern in (_RE_HTML_3D4D, _RE_HTML_AT, _RE_PLACE_PIN, _RE_AT):
        m = pattern.search(html)
        if m:
            lat, lng = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    return None


def extract_place_name(url: str) -> str | None:
    m = _RE_PLACE_NAME.search(unquote(url))
    if not m:
        return None
    name = m.group(1).replace("+", " ").strip()
    return name or None


_SHORT_UNREACHABLE_MSG = (
    "Can't open maps.app.goo.gl / goo.gl short links from this server "
    "(network blocked). Open the link in your browser, copy the full "
    "google.com/maps URL from the address bar, and paste that instead."
)


async def resolve_maps_url(url: str) -> dict[str, float | str | None]:
    raw = url.strip()
    if not raw:
        raise ValueError("URL is required")
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    if not _host_allowed(raw):
        raise ValueError("Only Google Maps links are supported")

    final_url = raw
    coords = extract_coords(raw)
    if coords is None:
        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=httpx.Timeout(12.0, connect=8.0),
                headers=_BROWSER_HEADERS,
            ) as client:
                resp = await client.get(raw)
                final_url = str(resp.url)
                if not _host_allowed(final_url):
                    raise ValueError("Resolved URL is not a Google Maps link")
                coords = extract_coords(final_url)
                if coords is None:
                    coords = extract_coords_from_html(resp.text[:300_000])
        except (httpx.ConnectTimeout, httpx.ConnectError, httpx.TimeoutException) as exc:
            if _is_shortener(raw):
                raise ValueError(_SHORT_UNREACHABLE_MSG) from exc
            raise ValueError(
                "Could not reach Google Maps. Check network or paste a full "
                "google.com/maps URL that includes coordinates."
            ) from exc
        except httpx.HTTPError as exc:
            if _is_shortener(raw):
                raise ValueError(_SHORT_UNREACHABLE_MSG) from exc
            raise

    if coords is None:
        if _is_shortener(raw):
            raise ValueError(_SHORT_UNREACHABLE_MSG)
        raise ValueError(
            "Could not find coordinates in that Maps link. "
            "Paste a full google.com/maps URL (with @lat,lng in the address)."
        )

    lat, lng = coords
    return {
        "lat": lat,
        "lng": lng,
        "place_name": extract_place_name(final_url),
        "resolved_url": final_url,
    }
