"""Geocoding helpers.

Station coordinates come from offline lookup tables built from the GeoNames
US dump (no third-party calls at request time).  Free-form start/finish
locations are geocoded in two steps:

  1. a fast offline lookup for ``City, ST`` / ``City, State`` inputs, then
  2. Nominatim (OpenStreetMap, free, no API key) for anything else.

Only successful results are cached, so a transient network failure never
"sticks" and blocks later requests.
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
_geocode_cache: dict[str, tuple[float, float, str]] = {}
_nominatim_last_call = 0.0
_nominatim_lock = threading.Lock()

_US_STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR",
    "CALIFORNIA": "CA", "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE",
    "DISTRICT OF COLUMBIA": "DC", "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI",
    "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI",
    "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX",
    "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}

_COUNTRY_TOKENS = {"USA", "US", "U.S.", "U.S.A.", "UNITED STATES", "UNITED STATES OF AMERICA"}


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


def parse_us_city_state(query: str) -> tuple[str, str] | None:
    """Return (state_abbr, city) for a simple ``City, ST`` query, else None.

    Only the plain two-part form is handled offline; anything that looks like a
    street address is left to Nominatim.
    """
    parts = [p.strip() for p in query.split(",") if p.strip()]
    while parts and parts[-1].upper() in _COUNTRY_TOKENS:
        parts.pop()
    if len(parts) != 2:
        return None
    state = _US_STATES.get(parts[1].upper(), parts[1].upper())
    if len(state) != 2:
        return None
    return state, parts[0]


def _offline_geocode_us(query: str) -> tuple[float, float, str] | None:
    parsed = parse_us_city_state(query)
    if not parsed:
        return None
    state, city = parsed
    coords = lookup_city_coords(state, city)
    if not coords:
        return None
    return coords[0], coords[1], f"{city.title()}, {state}"


def _geocode_nominatim(q: str) -> tuple[float, float, str] | None:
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
            return None

    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    item = data[0]
    if "lat" not in item or "lon" not in item:
        return None
    try:
        return float(item["lat"]), float(item["lon"]), item.get("display_name", q)
    except (TypeError, ValueError):
        return None


def geocode_place(query: str) -> tuple[float, float, str] | None:
    """Geocode a free-form place name to (lat, lon, display_name).

    Tries the offline ``City, ST`` lookup first, then Nominatim.  Only
    successful results are cached (never failures).  Returns None when the
    place cannot be found.
    """
    q = query.strip()
    if not q:
        return None

    cache_key = q.lower()
    if settings.ENABLE_CACHE:
        cached = _geocode_cache.get(cache_key)
        if cached is not None:
            return cached

    result = _offline_geocode_us(q)
    if result is None:
        result = _geocode_nominatim(q)

    if result is not None and settings.ENABLE_CACHE:
        _geocode_cache[cache_key] = result
    return result
