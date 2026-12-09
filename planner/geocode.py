"""Geocoding helpers.

Station coordinates come from an offline lookup table built from the
GeoNames US dump (no third-party calls at request time).  The free-form
start/finish locations supplied by the user are geocoded with Nominatim
(OpenStreetMap, free, no API key), and results are cached in memory.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse

import requests

from django.conf import settings

_CITY_LOOKUP = None
_LOOKUP_LOCK = threading.Lock()

# Nominatim asks for at most ~1 request/second; a small in-process cache plus
# throttling keeps us polite and fast.
_nominatim_cache: dict[str, tuple[float, float, str] | None] = {}
_nominatim_last_call = 0.0
_nominatim_lock = threading.Lock()


def _normalize_city(name: str) -> str:
    """Light normalization to improve GeoNames matching."""
    s = name.strip().upper()
    s = s.replace("ST.", "SAINT").replace("ST ", "SAINT ")
    s = s.replace("MT.", "MOUNT").replace("MT ", "MOUNT ")
    s = s.replace("FT.", "FORT").replace("FT ", "FORT ")
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _normalize_state(state: str) -> str:
    return state.strip().upper()[:2]


def load_city_lookup() -> dict:
    """Load (state, city) -> [lat, lon, pop] once."""
    global _CITY_LOOKUP
    if _CITY_LOOKUP is None:
        with _LOOKUP_LOCK:
            if _CITY_LOOKUP is None:
                with open(settings.CITY_LOOKUP_FILE, encoding="utf-8") as f:
                    raw = json.load(f)
                _CITY_LOOKUP = raw
    return _CITY_LOOKUP


def lookup_city_coords(state: str, city: str) -> tuple[float, float] | None:
    lookup = load_city_lookup()
    key = f"{_normalize_state(state)}|{_normalize_city(city)}"
    hit = lookup.get(key)
    if hit is None:
        return None
    return float(hit[0]), float(hit[1])


def geocode_place(query: str) -> tuple[float, float, str] | None:
    """Geocode a free-form place name to (lat, lon, display_name).

    Uses Nominatim with `countrycodes=us` and caches results in memory.
    Returns None when the place cannot be found.
    """
    q = query.strip()
    if not q:
        return None
    cache_key = q.lower()
    if settings.ENABLE_CACHE and cache_key in _nominatim_cache:
        return _nominatim_cache[cache_key]

    with _nominatim_lock:
        # Respect Nominatim's ~1 req/s usage policy.
        global _nominatim_last_call
        wait = 1.1 - (time.time() - _nominatim_last_call)
        if wait > 0:
            time.sleep(wait)
        _nominatim_last_call = time.time()

        params = {
            "q": q,
            "format": "json",
            "limit": 1,
            "countrycodes": "us",
            "addressdetails": 0,
        }
        url = f"{settings.NOMINATIM_SEARCH_URL}?{urllib.parse.urlencode(params)}"
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": settings.NOMINATIM_USER_AGENT},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception:
            result = None
        else:
            if data and "lat" in data[0] and "lon" in data[0]:
                result = (
                    float(data[0]["lat"]),
                    float(data[0]["lon"]),
                    data[0].get("display_name", q),
                )
            else:
                result = None

    _nominatim_cache[cache_key] = result
    return result
