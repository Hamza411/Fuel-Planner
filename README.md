# ⛽ Fuel Route Planner

A Django REST API that, given a **start** and **finish** location inside the
USA, returns:

1. **The driving route** as GeoJSON (drawable on a map),
2. **The optimal places to fuel up** along the way — minimizing total fuel cost
   from real truck-stop retail prices, and
3. **The total money spent on fuel.**

The vehicle is assumed to have a **500-mile maximum range** and **10 miles per
gallon**, so long trips produce multiple refuelling stops.

---

## Quick start

### Docker (recommended)

```bash
docker compose up --build
# then open http://localhost:8000/  (map UI)
#      or  http://localhost:8000/api/v1/route/?start=New York, NY&finish=Los Angeles, CA
```

Set `DJANGO_SECRET_KEY` (and `DEBUG`/`ALLOWED_HOSTS`) via a `.env` file or your
shell — see [`.env.example`](.env.example).

### Local (no Docker)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then edit DJANGO_SECRET_KEY
python manage.py migrate
python manage.py load_stations  # loads data/fuel-prices.csv + geocodes
python manage.py runserver
```

---

## Free APIs used (no key required)

| Purpose              | Service                                                            | Calls per request |
|----------------------|--------------------------------------------------------------------|-------------------|
| Driving route        | [OSRM](https://project-osrm.org) public server                      | **1**             |
| Geocode start/finish | [Nominatim](https://nominatim.openstreetmap.org) (OpenStreetMap)   | 2 (max)           |
| Station locations    | Travel Mapping [HighwayData](https://github.com/compdude/HighwayData) (interstate exits) + GeoNames (cities), resolved **offline** at load time | 0 |
| Map tiles (UI)       | [Esri World Street Map](https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer) via Leaflet (keyless) | browser only      |

The routing service is called exactly **once** per unique route (cached in
memory); repeat queries are instant. Geocoding of start/finish is also cached
and throttled to respect Nominatim's ~1 req/s policy.

---

## How the fuel optimisation works

1. **Geocode** the start and finish (Nominatim) and fetch the driving route
   (OSRM) with full geometry.
2. **Project** stations near the route onto the polyline to get a *milepost*
   (distance along the route). Stations more than 30 mi off the route are
   ignored; stations at the same milepost are clustered, keeping the cheapest.
3. Run a **greedy gas-station algorithm** to minimise cost:

   > At the current position with some fuel in the tank:
   > - if a *cheaper* station is reachable within 500 mi, buy **exactly enough**
   >   to reach the nearest one;
   > - otherwise fill the tank and drive to the **cheapest** station within range;
   > - the destination is treated as a zero-price target so you never over-buy.

   This is the classic optimal strategy for the bounded-tank refuelling
   problem. Small "top-up" quantities are intentional — buying only enough to
   reach a cheaper station defers purchasing to the cheaper price.

The vehicle **starts with a full tank at no charge**; `total_cost` is the money
spent at fuel-ups along the route.

### Station geocoding precision

The price list only has city/state plus a free-form address (e.g.
`I-44, EXIT 283 & US-69`). Stations are resolved in two tiers:

1. **`interstate_exit`** — the address is parsed for an interstate + exit
   number and matched against a free, offline lookup of ~17k US interstate
   exits (Travel Mapping / OSM), giving coordinates accurate to ~0.5 mi.
2. **`city_centroid`** — fallback to the GeoNames city centroid (~8 mi
   accuracy).

Every stop reports its `geocode_source` and `geocode_accuracy_miles` so the
approximation is transparent. (~44% of stations resolve to exact exits.)

---

## API

### `GET /api/v1/route/`

| Parameter    | Description                                                       |
|--------------|-------------------------------------------------------------------|
| `start`      | Free-form start location, e.g. `New York, NY`                     |
| `finish`     | Free-form finish location, e.g. `Los Angeles, CA`                 |
| `start_lat`, `start_lon`, `finish_lat`, `finish_lon` | *Optional* — pass coordinates to skip geocoding and speed the call up |

Rate limited to **30 requests/minute** (configurable via `API_THROTTLE_RATE`).
The legacy `/api/route/` path redirects to the versioned endpoint.

Example response (abridged):

```json
{
  "start":  {"query": "New York, NY", "lat": 40.71, "lon": -74.01},
  "finish": {"query": "Los Angeles, CA", "lat": 34.05, "lon": -118.24},
  "route":  {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[-74.01,40.71], ...]}},
  "vehicle": {"range_miles": 500, "mpg": 10, "tank_gallons": 50.0},
  "fuel_plan": {
    "total_miles": 2794.01,
    "total_cost": 692.0,
    "total_gallons": 229.4,
    "remaining_tank_gallons": 0.0,
    "feasible": true,
    "stops": [
      {"name": "SHEETZ #639", "city": "Youngstown", "state": "OH",
       "price_per_gallon": 3.059, "gallons": 5.0, "cost": 15.29,
       "milepost": 385.92, "lat": 41.0, "lon": -80.65,
       "geocode_source": "interstate_exit", "geocode_accuracy_miles": 0.5}
    ]
  },
  "candidate_station_count": 315
}
```

---

## Configuration (environment variables)

| Variable                    | Default                          | Purpose                         |
|-----------------------------|----------------------------------|---------------------------------|
| `DJANGO_SECRET_KEY`         | insecure dev key                 | **Set in production.**          |
| `DEBUG`                     | `False`                          | Django debug mode               |
| `ALLOWED_HOSTS`             | `localhost,127.0.0.1`            | Comma-separated host list       |
| `API_THROTTLE_RATE`         | `30/min`                         | DRF throttle rate               |
| `SQLITE_PATH`               | `<BASE_DIR>/db.sqlite3`          | SQLite DB location              |
| `VEHICLE_RANGE_MILES`       | `500`                            | Full-tank range                 |
| `VEHICLE_MPG`               | `10`                             | Miles per gallon                |
| `MAX_STATION_DISTANCE_MILES`| `30.0`                           | Max station↔route offset        |

---

## Project layout

```
fuelplanner/            # Django project (settings, urls)
planner/
  models.py             # Station model (incl. geocode_source/accuracy)
  serializers.py        # DRF input/output serializers
  route.py              # OSRM routing + projection + greedy optimizer
  geocode.py            # Nominatim geocoding (start/finish) + city lookup
  geocoders.py          # station geocoding: interstate-exit + city fallback
  views.py              # /api/v1/route/ (DRF) and the map page
  management/commands/load_stations.py
templates/planner/map.html   # Leaflet map UI
data/
  fuel-prices.csv       # supplied price list
  us_cities.json        # city -> lat/lon (GeoNames)
  interstate_exits.json # interstate+exit -> lat/lon (Travel Mapping)
Dockerfile
docker-compose.yml
entrypoint.sh
```

## Rebuilding the offline lookups (optional)

```bash
# city centroids (GeoNames)
curl -s -o data/US.zip https://download.geonames.org/export/dump/US.zip
unzip -o data/US.zip US.txt -d data
# ...then run the P-class extraction that generates data/us_cities.json

# interstate exits (Travel Mapping)
git clone --depth 1 --filter=blob:none --sparse https://github.com/compdude/HighwayData.git
# ...then parse hwy_data/*/usai/*.wpt into data/interstate_exits.json

python manage.py load_stations
```

## Tests

```bash
python manage.py test planner
```

Covers the optimizer against known optima, infeasible routes, projection,
clustering, address parsing, station geocoding and the API validation/response.

---

## Assumptions & limitations

- **Start fuel is free** (assumed full tank at departure).
- **Static fuel prices** from the supplied list (no time-of-day variation).
- ~44% of stations resolve to exact interstate exits; the rest use city
  centroids. Canadian rows in the source file are out of scope (USA-only).
- The route service is OSRM's shared demo server; for production, host your own
  OSRM instance (or use a keyed provider) for an SLA.
