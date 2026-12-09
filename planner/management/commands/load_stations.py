"""Load the fuel-price CSV into the Station model and geocode each station.

Geocoding is done offline against a GeoNames US lookup table so that no
third-party calls are needed for the ~8k stations.

Usage:
    python manage.py load_stations [path/to/fuel-prices.csv]
"""
from __future__ import annotations

import csv

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings

from planner.geocoders import geocode_station
from planner.models import Station


class Command(BaseCommand):
    help = "Load fuel prices from CSV and geocode stations."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", nargs="?", default=str(settings.BASE_DIR / "data" / "fuel-prices.csv"))
        parser.add_argument(
            "--if-empty",
            action="store_true",
            help="Skip loading if stations already exist (for container restarts).",
        )

    def handle(self, *args, **options):
        path = options["csv_path"]
        if options["if_empty"] and Station.objects.exists():
            self.stdout.write(self.style.SUCCESS(f"Stations already loaded ({Station.objects.count()}); skipping."))
            return
        self.stdout.write(f"Loading stations from {path}")

        rows = []
        seen = set()
        with open(path, newline="", encoding="utf-8", errors="replace") as f:
            for r in csv.DictReader(f):
                try:
                    price = float(r["Retail Price"])
                except (KeyError, ValueError):
                    continue
                key = (
                    r.get("OPIS Truckstop ID", "").strip(),
                    r.get("Truckstop Name", "").strip(),
                    r.get("Address", "").strip(),
                    r.get("City", "").strip(),
                    r.get("State", "").strip().upper(),
                    price,
                )
                if key in seen:
                    continue
                seen.add(key)
                rows.append(
                    {
                        "opis_id": _to_int(r.get("OPIS Truckstop ID")),
                        "name": r.get("Truckstop Name", "").strip(),
                        "address": r.get("Address", "").strip(),
                        "city": r.get("City", "").strip(),
                        "state": r.get("State", "").strip().upper(),
                        "rack_id": r.get("Rack ID", "").strip(),
                        "price": price,
                    }
                )

        geocoded = 0
        by_source = {"interstate_exit": 0, "city_centroid": 0}
        stations = []
        for row in rows:
            geo = geocode_station(row["state"], row["city"], row["address"])
            if geo is not None:
                geocoded += 1
                by_source[geo["source"]] = by_source.get(geo["source"], 0) + 1
            stations.append(
                Station(
                    opis_id=row["opis_id"],
                    name=row["name"],
                    address=row["address"],
                    city=row["city"],
                    state=row["state"],
                    rack_id=row["rack_id"],
                    retail_price=row["price"],
                    lat=geo["lat"] if geo else None,
                    lon=geo["lon"] if geo else None,
                    geocode_source=geo["source"] if geo else "",
                    geocode_accuracy_miles=geo["accuracy_miles"] if geo else None,
                )
            )

        Station.objects.all().delete()
        Station.objects.bulk_create(stations, batch_size=1000)

        self.stdout.write(
            self.style.SUCCESS(
                f"Loaded {len(stations)} stations; {geocoded} geocoded "
                f"({geocoded / len(stations) * 100:.1f}%)  "
                f"[interstate_exit={by_source['interstate_exit']}, "
                f"city_centroid={by_source['city_centroid']}]"
            )
        )


def _to_int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None
