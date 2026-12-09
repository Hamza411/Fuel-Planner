from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET
import requests
from rest_framework import status
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from .geocode import geocode_place
from .models import Station
from .route import build_fuel_plan
from .serializers import RouteQuerySerializer


@require_GET
def map_page(request):
    return render(
        request,
        "planner/map.html",
        {
            "map_tile_url": settings.MAP_TILE_URL,
            "map_tile_attribution": settings.MAP_TILE_ATTRIBUTION,
        },
    )


@api_view(["GET"])
@throttle_classes([AnonRateThrottle])
def route_api(request):
    """Plan a route and its optimal fuel stops.

    Query params:
      start / finish                 free-form US locations
      start_lat, start_lon           optional exact start coordinates
      finish_lat, finish_lon         optional exact finish coordinates
    """
    serializer = RouteQuerySerializer(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    start_q = (data.get("start") or "").strip()
    finish_q = (data.get("finish") or "").strip()
    start_lat = data.get("start_lat")
    start_lon = data.get("start_lon")
    finish_lat = data.get("finish_lat")
    finish_lon = data.get("finish_lon")

    start_info = {"query": start_q, "display_name": start_q}
    finish_info = {"query": finish_q, "display_name": finish_q}

    # Resolve coordinates (at most 2 Nominatim calls).
    if start_lat is None or start_lon is None:
        geo = geocode_place(start_q)
        if geo is None:
            return Response(
                {"error": f"Could not geocode start location: {start_q}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        start_lat, start_lon, start_info["display_name"] = geo
    if finish_lat is None or finish_lon is None:
        geo = geocode_place(finish_q)
        if geo is None:
            return Response(
                {"error": f"Could not geocode finish location: {finish_q}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        finish_lat, finish_lon, finish_info["display_name"] = geo

    start_info.update({"lat": start_lat, "lon": start_lon})
    finish_info.update({"lat": finish_lat, "lon": finish_lon})

    try:
        result = build_fuel_plan(start_lat, start_lon, finish_lat, finish_lon, Station.objects.all())
    except requests.RequestException as exc:  # routing service unreachable / HTTP error
        return Response(
            {"error": f"Routing service unavailable: {exc}"},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    except Exception as exc:  # unexpected internal error
        return Response(
            {"error": f"Could not build route: {exc}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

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
            "Vehicle is assumed to start with a full tank at no charge; "
            "'total_cost' is the money spent at fuel-ups along the route.",
            "Station positions are geocoded to the exact interstate exit when the "
            "address names one, otherwise to the city centroid; each stop reports "
            "its 'geocode_source' and 'geocode_accuracy_miles'.",
        ],
    }
    return Response(payload)
