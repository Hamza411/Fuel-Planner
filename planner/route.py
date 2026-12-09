"""Routing + fuel-optimisation engine.

Free third-party services (no API key):
  * OSRM public server  -> one call for the driving route geometry.
  * Nominatim (in geocode.py) -> two calls for start/finish geocoding.

Station locations are projected onto the route polyline (offline, using
numpy) to obtain a "milepost" (distance along the route) for each candidate
station.  A greedy gas-station algorithm then finds the minimum-cost
refuelling plan for a vehicle with a bounded tank, starting full.
"""
from __future__ import annotations

import math
import threading
import time
from typing import Iterable

import numpy as np
import requests

from django.conf import settings

EARTH_RADIUS_MILES = 3958.7613

# Small in-process cache: (rounded start, rounded end) -> route payload.
_route_cache: dict[tuple, dict] = {}
_route_cache_lock = threading.Lock()
_ROUTE_CACHE_MAX = 512


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def get_route(lat1: float, lon1: float, lat2: float, lon2: float) -> dict:
    """Return {'coords': [[lon,lat],...], 'distance_miles': float} from OSRM."""
    key = (round(lat1, 4), round(lon1, 4), round(lat2, 4), round(lon2, 4))
    if settings.ENABLE_CACHE and key in _route_cache:
        return _route_cache[key]

    url = f"{settings.OSRM_ROUTE_URL}/{lon1},{lat1};{lon2},{lat2}"
    params = {
        "overview": "full",
        "geometries": "geojson",
        "steps": "false",
        "annotations": "false",
    }
    resp = requests.get(url, params=params, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RuntimeError("Routing service returned no route.")
    route = data["routes"][0]
    coords = route["geometry"]["coordinates"]
    distance_miles = route.get("distance", 0.0) / 1609.344

    payload = {"coords": coords, "distance_miles": distance_miles}
    with _route_cache_lock:
        _route_cache[key] = payload
        if len(_route_cache) > _ROUTE_CACHE_MAX:
            _route_cache.pop(next(iter(_route_cache)))
    return payload


def _cumulative_miles(coords: np.ndarray) -> np.ndarray:
    """coords: (N, 2) of [lon, lat]. Returns (N,) cumulative miles along path."""
    lons = np.radians(coords[:, 0])
    lats = np.radians(coords[:, 1])
    dlon = np.diff(lons)
    dlat = np.diff(lats)
    a = np.sin(dlat / 2) ** 2 + np.cos(lats[:-1]) * np.cos(lats[1:]) * np.sin(dlon / 2) ** 2
    a = np.clip(a, 0.0, 1.0)
    seg = 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))
    cum = np.concatenate(([0.0], np.cumsum(seg)))
    return cum


def _downsample(coords: np.ndarray, max_points: int = 2000) -> np.ndarray:
    n = len(coords)
    if n <= max_points:
        return coords
    stride = int(math.ceil(n / max_points))
    idx = np.arange(0, n, stride)
    # Always include the final point so the route end is exact.
    if idx[-1] != n - 1:
        idx = np.append(idx, n - 1)
    return coords[idx]


def project_stations(coords: list, stations: Iterable[dict]) -> list[dict]:
    """Project stations onto the route polyline.

    coords: [[lon, lat], ...] in route order.
    stations: iterable of dicts with keys lat, lon, plus any metadata.

    Returns a list of dicts (sorted by milepost) with added keys:
    milepost (miles along route) and distance_miles (perpendicular offset).
    """
    pts = np.asarray(coords, dtype=float)  # (N, 2) lon, lat
    pts = _downsample(pts)
    cum = _cumulative_miles(pts)

    route_lons = np.radians(pts[:, 0])
    route_lats = np.radians(pts[:, 1])
    cos_route_lats = np.cos(route_lats)

    max_dist = settings.MAX_STATION_DISTANCE_MILES
    results = []

    station_list = [s for s in stations if s.get("lat") is not None and s.get("lon") is not None]
    # Chunk to keep memory bounded.
    chunk = 1000
    for start in range(0, len(station_list), chunk):
        group = station_list[start : start + chunk]
        lats = np.radians(np.array([s["lat"] for s in group], dtype=float))
        lons = np.radians(np.array([s["lon"] for s in group], dtype=float))
        # (M, N) distances: broadcast station (M,1) against route (N,).
        dlat = route_lats[None, :] - lats[:, None]
        dlon = route_lons[None, :] - lons[:, None]
        a = np.sin(dlat / 2) ** 2 + cos_route_lats[None, :] * np.cos(lats)[:, None] * np.sin(dlon / 2) ** 2
        a = np.clip(a, 0.0, 1.0)
        d = 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))
        nearest_idx = np.argmin(d, axis=1)
        nearest_dist = d[np.arange(len(group)), nearest_idx]

        for s, idx, dist in zip(group, nearest_idx, nearest_dist):
            if dist <= max_dist:
                item = dict(s)
                item["milepost"] = float(cum[idx])
                item["distance_miles"] = float(dist)
                results.append(item)

    results.sort(key=lambda x: x["milepost"])
    return results


def _cluster_stations(projected: list[dict], tolerance_miles: float = 0.5) -> list[dict]:
    """Merge stations that sit at (nearly) the same milepost, keeping cheapest."""
    if not projected:
        return []
    grouped: dict[int, dict] = {}
    for s in projected:
        bucket = int(round(s["milepost"] / tolerance_miles))
        cur = grouped.get(bucket)
        if cur is None or s["retail_price"] < cur["retail_price"]:
            grouped[bucket] = s
    merged = list(grouped.values())
    merged.sort(key=lambda x: x["milepost"])
    return merged


def optimize_fuel(stations: list[dict], total_miles: float):
    """Minimum-cost refuelling plan (greedy gas-station algorithm).

    stations: list of dicts sorted by 'milepost', each with 'retail_price'.

    Returns dict with keys:
      stops: list of stop dicts (station + gallons + cost + milepost),
      total_cost, total_gallons, total_miles, feasible, remaining_tank_gallons.
    """
    range_miles = settings.VEHICLE_RANGE_MILES
    mpg = settings.VEHICLE_MPG
    tank_gallons = range_miles / mpg

    # (distance, price, station). Stations at/after the destination are dropped
    # so the destination is always the final point (projection can put a station
    # a fraction of a mile beyond the route end).
    pts = [(0.0, 0.0, None)]
    for s in stations:
        d = s["milepost"]
        if 0.0 <= d < total_miles:
            pts.append((d, s["retail_price"], s))
    pts.append((total_miles, 0.0, None))
    pts.sort(key=lambda p: p[0])

    n = len(pts)
    cost = 0.0
    tank = tank_gallons
    stops = []
    feasible = True
    i = 0
    max_look = 0

    while i < n - 1:
        cur_d, cur_p, cur_station = pts[i]
        j = i + 1
        first_cheaper = None
        cheapest_idx = None
        cheapest_p = float("inf")
        while j < n and pts[j][0] - cur_d <= range_miles + 1e-9:
            # Strictly cheaper only: equal-priced stations yield no saving and
            # would produce pointless micro top-offs.
            if first_cheaper is None and pts[j][1] < cur_p:
                first_cheaper = j
            if pts[j][1] < cheapest_p:
                cheapest_p = pts[j][1]
                cheapest_idx = j
            j += 1
        max_look = max(max_look, j - i - 1)

        if first_cheaper is not None:
            target_d = pts[first_cheaper][0]
            need = (target_d - cur_d) / mpg
            buy = max(0.0, need - tank)
            cost += buy * cur_p
            tank = tank + buy - need
            if buy > 1e-9:
                stops.append(_make_stop(cur_station, cur_d, buy, cur_p))
            i = first_cheaper
        else:
            if cheapest_idx is None:
                feasible = False
                break
            target_d = pts[cheapest_idx][0]
            buy = tank_gallons - tank
            cost += buy * cur_p
            tank = tank_gallons
            need = (target_d - cur_d) / mpg
            tank -= need
            if buy > 1e-9:
                stops.append(_make_stop(cur_station, cur_d, buy, cur_p))
            i = cheapest_idx

    return {
        "stops": stops,
        "total_cost": round(cost, 2),
        "total_gallons": round(sum(s["gallons"] for s in stops), 2),
        "total_miles": round(total_miles, 2),
        "feasible": feasible,
        "remaining_tank_gallons": round(tank, 2),
    }


def _make_stop(station: dict | None, milepost: float, gallons: float, price: float) -> dict:
    st = station or {}
    return {
        "name": st.get("name", "Start"),
        "city": st.get("city", ""),
        "state": st.get("state", ""),
        "address": st.get("address", ""),
        "price_per_gallon": round(float(price), 3),
        "gallons": round(float(gallons), 2),
        "cost": round(float(gallons) * float(price), 2),
        "milepost": round(float(milepost), 2),
        "lat": station.get("lat"),
        "lon": station.get("lon"),
        "geocode_source": station.get("geocode_source", ""),
        "geocode_accuracy_miles": station.get("geocode_accuracy_miles"),
    }


def build_fuel_plan(start_lat: float, start_lon: float, end_lat: float, end_lon: float,
                    stations_queryset):
    """Full pipeline: route -> project -> cluster -> optimise."""
    route = get_route(start_lat, start_lon, end_lat, end_lon)
    coords = route["coords"]
    total_miles = route["distance_miles"]

    # Bound the station set to a box around the route (stations far from the
    # route can never be optimal, and this keeps short routes fast).
    lats = [c[1] for c in coords]
    lons = [c[0] for c in coords]
    pad = settings.MAX_STATION_DISTANCE_MILES + 25.0  # miles of extra buffer
    dlat = pad / 69.0
    mean_lat = math.radians((min(lats) + max(lats)) / 2.0)
    dlon = pad / (69.0 * max(0.2, math.cos(mean_lat)))
    qs = stations_queryset.filter(
        lat__isnull=False,
        lon__isnull=False,
        lat__range=(min(lats) - dlat, max(lats) + dlat),
        lon__range=(min(lons) - dlon, max(lons) + dlon),
    )

    station_dicts = [
        {
            "lat": s.lat,
            "lon": s.lon,
            "retail_price": s.retail_price,
            "name": s.name,
            "city": s.city,
            "state": s.state,
            "address": s.address,
            "geocode_source": s.geocode_source,
            "geocode_accuracy_miles": s.geocode_accuracy_miles,
        }
        for s in qs.only(
            "lat", "lon", "retail_price", "name", "city", "state", "address",
            "geocode_source", "geocode_accuracy_miles",
        )
    ]

    projected = project_stations(coords, station_dicts)
    candidates = _cluster_stations(projected)
    plan = optimize_fuel(candidates, total_miles)

    return {
        "route": route,
        "candidates": candidates,
        "plan": plan,
    }
