# ⛽ Fuel Route Planner

A Django API that, given a **start** and **finish** location inside the USA, returns:

1. **The driving route** as GeoJSON (so it can be drawn on a map), and
2. **The optimal places to fuel up** along the way — minimizing total fuel cost
   based on real truck-stop retail prices, and
3. **The total money spent on fuel.**

The vehicle is assumed to have a **500-mile maximum range** and **10 miles per
gallon**, so long trips produce multiple refuelling stops.

---

## Try it

```bash
# one terminal
pip install -r requirements.txt
python manage.py migrate
python manage.py load_stations        # loads data/fuel-prices.csv + geocodes
python manage.py runserver

# another terminal
curl "http://127.0.0.1:8000/api/route/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA"
```

Then open **http://127.0.0.1:8000/** in a browser for an interactive Leaflet map
with the route and fuel stops marked.

---

## Free APIs used (no key required)

| Purpose            | Service                                            | Calls per request |
|--------------------|----------------------------------------------------|-------------------|
| Driving route      | [OSRM](https://project-osrm.org) public server      | **1**             |
| Geocode start/end  | [Nominatim](https://nominatim.openstreetmap.org) (OpenStreetMap) | 2 (max) |
| Station locations  | GeoNames US dump, resolved **offline** at load time | 0                |
| Map tiles (UI)     | [OpenStreetMap](https://www.openstreetmap.org) via Leaflet | browser only |

The routing service is called exactly **once** per unique route; results are
cached in memory, so repeat queries are instant. Geocoding of start/finish is
also cached and throttled to respect Nominatim's ~1 req/s policy.

---

## How the fuel optimisation works

1. **Geocode** the start and finish (Nominatim), and fetch the driving route
   (OSRM) with full geometry.
2. **Project** every station near the route onto the polyline to get a
   *milepost* (distance along the route). Stations are geocoded to their
   **city centroid** (from GeoNames) because the price list only contains
   city/state — positions are accurate to within a few miles. Stations more
   than 30 miles off the route are ignored.
3. **Cluster** stations that sit at nearly the same milepost, keeping the
   cheapest.
4. Run a **greedy gas-station algorithm** to minimize cost:

   > At the current position with some fuel in the tank:
   > - if a *cheaper* station is reachable within 500 miles, buy **exactly
   >   enough** to reach the nearest one;
   > - otherwise fill the tank and drive to the **cheapest** station within
   >   range;
   > - the destination is treated as a zero-price target so you never over-buy.

   This is the classic optimal strategy for the bounded-tank refuelling
   problem. Small "top-up" quantities appear when a cheaper station is just
   ahead — buying only enough to reach it defers more purchasing to the cheaper
   price.

The vehicle is assumed to **start with a full tank at no charge**, so
`total_cost` is the money spent at fuel-ups along the route.

---

## API

### `GET /api/route/`

| Parameter    | Description                                                       |
|--------------|-------------------------------------------------------------------|
| `start`      | Free-form start location, e.g. `New York, NY`                     |
| `finish`     | Free-form finish location, e.g. `Los Angeles, CA`                 |
| `start_lat`, `start_lon`, `finish_lat`, `finish_lon` | *Optional* — pass coordinates to skip geocoding and speed the call up |

Example response (abridged):

```json
{
  "start":  {"query": "New York, NY", "lat": 40.71, "lon": -74.01},
  "finish": {"query": "Los Angeles, CA", "lat": 34.05, "lon": -118.24},
  "route":  {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[-74.01,40.71], ...]}},
  "vehicle": {"range_miles": 500, "mpg": 10, "tank_gallons": 50.0},
  "fuel_plan": {
    "total_miles": 2794.01,
    "total_cost": 691.94,
    "total_gallons": 229.4,
    "remaining_tank_gallons": 0.0,
    "feasible": true,
    "stops": [
      {"name": "SHEETZ #639", "city": "Youngstown", "state": "OH",
       "price_per_gallon": 3.059, "gallons": 5.0, "cost": 15.29,
       "milepost": 385.92, "lat": 41.1, "lon": -80.65}
    ]
  },
  "candidate_station_count": 315
}
```

---

## Project layout

```
fuelplanner/            # Django project (settings, urls)
planner/
  models.py             # Station model
  route.py              # OSRM routing + projection + greedy optimizer
  geocode.py            # Nominatim geocoding + offline city lookup
  views.py              # /api/route/ and the map page
  management/commands/load_stations.py
templates/planner/map.html   # Leaflet map UI
data/
  fuel-prices.csv       # supplied price list
  us_cities.json        # city -> lat/lon lookup (built from GeoNames)
```

## Rebuilding the city lookup (optional)

`data/us_cities.json` ships with the repo. To rebuild it from scratch:

```bash
curl -s -o data/US.zip https://download.geonames.org/export/dump/US.zip
unzip -o data/US.zip US.txt -d data
# then re-run the P-class extraction used to generate us_cities.json
python manage.py load_stations
```

## Tests

```bash
python manage.py test planner
```

Covers the optimizer against known optima, infeasible routes, projection and
clustering.

---

## Assumptions & limitations

- **Stations are geocoded to city centroids** (the price list has no exact
  coordinates), so station markers are approximate. ~92% of rows geocoded;
  the remainder are Canadian provinces (out of scope for a USA-only route) and
  a few unmatched US city spellings.
- **Start fuel is free** (assumed full tank at departure).
- **No fuel-price or traffic time variation** — prices are the supplied static
  list.
- The route service is OSRM's shared demo server; for production, host your own
  OSRM instance or use a keyed provider for an SLA.
