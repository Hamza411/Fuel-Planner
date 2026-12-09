from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from .geocode import geocode_place
from .models import Station
from .route import build_fuel_plan


def _float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@require_GET
def route_api(request):
    start_q = (request.GET.get("start") or "").strip()
    finish_q = (request.GET.get("finish") or "").strip()

    # Optional: allow passing coordinates directly to skip geocoding.
    start_lat = _float_or_none(request.GET.get("start_lat"))
    start_lon = _float_or_none(request.GET.get("start_lon"))
    finish_lat = _float_or_none(request.GET.get("finish_lat"))
    finish_lon = _float_or_none(request.GET.get("finish_lon"))

    start_info = {"query": start_q, "display_name": start_q}
    finish_info = {"query": finish_q, "display_name": finish_q}

    # Resolve coordinates (2 Nominatim calls max).
    if start_lat is None or start_lon is None:
        if not start_q:
            return JsonResponse({"error": "Missing 'start' location."}, status=400)
        geo = geocode_place(start_q)
        if geo is None:
            return JsonResponse(
                {"error": f"Could not geocode start location: {start_q}"}, status=400
            )
        start_lat, start_lon, start_info["display_name"] = geo
    if finish_lat is None or finish_lon is None:
        if not finish_q:
            return JsonResponse({"error": "Missing 'finish' location."}, status=400)
        geo = geocode_place(finish_q)
        if geo is None:
            return JsonResponse(
                {"error": f"Could not geocode finish location: {finish_q}"}, status=400
            )
        finish_lat, finish_lon, finish_info["display_name"] = geo

    start_info.update({"lat": start_lat, "lon": start_lon})
    finish_info.update({"lat": finish_lat, "lon": finish_lon})

    try:
        result = build_fuel_plan(
            start_lat, start_lon, finish_lat, finish_lon, Station.objects.all()
        )
    except Exception as exc:  # routing/network failure
        return JsonResponse({"error": f"Routing failed: {exc}"}, status=502)

    route = result["route"]
    plan = result["plan"]

    geojson = {
        "type": "Feature",
        "properties": {"distance_miles": round(route["distance_miles"], 2)},
        "geometry": {"type": "LineString", "coordinates": route["coords"]},
    }

    payload = {
        "start": start_info,
        "finish": finish_info,
        "route": geojson,
        "vehicle": {
            "range_miles": settings.VEHICLE_RANGE_MILES,
            "mpg": settings.VEHICLE_MPG,
            "tank_gallons": round(settings.VEHICLE_RANGE_MILES / settings.VEHICLE_MPG, 2),
        },
        "fuel_plan": plan,
        "candidate_station_count": len(result["candidates"]),
        "notes": [
            "Stations are geocoded to city centroids (offline GeoNames lookup); "
            "positions are approximate to within a few miles.",
            "Vehicle is assumed to start with a full tank at no charge; "
            "'total_cost' is the money spent at fuel-ups along the route.",
        ],
    }
    return JsonResponse(payload)


@require_GET
def map_page(request):
    return render(request, "planner/map.html")
