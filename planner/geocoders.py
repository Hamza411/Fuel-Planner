"""Station geocoding: precise interstate-exit lookup with city-centroid fallback.

The price list only provides an address (often an interstate + exit number),
a city and a state.  For maximum accuracy we:

  1. parse the address for an interstate (``I-44``) and exit number
     (``EXIT 283``), then resolve it against a free lookup built from the
     Travel Mapping HighwayData project (OpenStreetMap-derived exit coords);
  2. otherwise fall back to the city centroid from GeoNames.

Each resolved station records where its coordinates came from and a nominal
accuracy radius so the approximation is transparent to API consumers.
"""
from __future__ import annotations

import json
import re
import threading

from django.conf import settings

from .geocode import lookup_city_coords

_EXIT_LOOKUP = None
_EXIT_LOCK = threading.Lock()

EXIT_ACCURACY_MILES = 0.5
CITY_ACCURACY_MILES = 8.0

_INTERSTATE_RE = re.compile(r"\bI[- ](\d{1,3})([A-Za-z]?)\b")
_EXIT_RE = re.compile(r"\bEXIT\s*(\d{1,3})\s*-?\s*([A-Za-z]?)\b")


def load_exit_lookup() -> dict:
    global _EXIT_LOOKUP
    if _EXIT_LOOKUP is None:
        with _EXIT_LOCK:
            if _EXIT_LOOKUP is None:
                with open(settings.EXIT_LOOKUP_FILE, encoding="utf-8") as f:
                    _EXIT_LOOKUP = json.load(f)
    return _EXIT_LOOKUP


def parse_interstate_exit(address: str) -> tuple[str, str] | None:
    """Return (interstate, exit) e.g. ("44", "283"), or None."""
    a = (address or "").upper()
    im = _INTERSTATE_RE.search(a)
    if not im:
        return None
    interstate = im.group(1) + im.group(2).upper()
    em = _EXIT_RE.search(a)
    if not em:
        return None
    exit_num = str(int(em.group(1)))
    exit_letter = em.group(2).upper()
    return interstate, exit_num + exit_letter


def lookup_exit(state: str, interstate: str, exit_s: str) -> tuple[float, float] | None:
    key = f"{state.strip().upper()}|{interstate}|{exit_s}"
    return load_exit_lookup().get(key)


def geocode_station(state: str, city: str, address: str) -> dict:
    """Return {'lat','lon','source','accuracy_miles'} or None."""
    parsed = parse_interstate_exit(address)
    if parsed:
        interstate, exit_s = parsed
        coords = lookup_exit(state, interstate, exit_s)
        if coords:
            return {
                "lat": coords[0],
                "lon": coords[1],
                "source": "interstate_exit",
                "accuracy_miles": EXIT_ACCURACY_MILES,
            }
    coords = lookup_city_coords(state, city)
    if coords:
        return {
            "lat": coords[0],
            "lon": coords[1],
            "source": "city_centroid",
            "accuracy_miles": CITY_ACCURACY_MILES,
        }
    return None
