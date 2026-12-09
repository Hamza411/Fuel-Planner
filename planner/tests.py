from unittest import mock

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from planner.geocode import geocode_place, parse_us_city_state
from planner.geocoders import geocode_station, parse_interstate_exit
from planner.route import optimize_fuel, _cluster_stations, project_stations


class OptimizeFuelTests(SimpleTestCase):
    """Validate the greedy gas-station algorithm against known optima."""

    @override_settings(VEHICLE_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_optimal_multi_stop(self):
        # 1000 mi trip. Cheap fuel at 400 ($1) and 900 ($3).
        stations = [
            {"milepost": 250.0, "retail_price": 2.0, "name": "A"},
            {"milepost": 400.0, "retail_price": 1.0, "name": "B"},
            {"milepost": 600.0, "retail_price": 4.0, "name": "C"},
            {"milepost": 900.0, "retail_price": 3.0, "name": "D"},
        ]
        plan = optimize_fuel(stations, total_miles=1000.0)
        self.assertTrue(plan["feasible"])
        # Fill 40 gal @ $1 at mile 400, then 10 gal @ $3 at mile 900.
        self.assertEqual(plan["total_gallons"], 50.0)
        self.assertAlmostEqual(plan["total_cost"], 70.0, places=2)
        self.assertEqual([s["name"] for s in plan["stops"]], ["B", "D"])

    @override_settings(VEHICLE_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_no_stop_when_within_range(self):
        # 300 mi trip: no refuel needed, zero cost.
        stations = [{"milepost": 150.0, "retail_price": 3.0, "name": "A"}]
        plan = optimize_fuel(stations, total_miles=300.0)
        self.assertTrue(plan["feasible"])
        self.assertEqual(plan["total_cost"], 0.0)
        self.assertEqual(plan["stops"], [])

    @override_settings(VEHICLE_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_infeasible_gap(self):
        # Gap of 600 mi between stations exceeds 500-mi range.
        stations = [
            {"milepost": 200.0, "retail_price": 3.0, "name": "A"},
            {"milepost": 800.0, "retail_price": 3.0, "name": "B"},
        ]
        plan = optimize_fuel(stations, total_miles=1300.0)
        self.assertFalse(plan["feasible"])

    @override_settings(VEHICLE_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_buy_just_enough_to_cheaper(self):
        # At B ($4, mile 500, tank empty) a cheaper station C ($1, mile 600) is
        # within range: we buy exactly 10 gal to reach it, not a full tank.
        stations = [
            {"milepost": 250.0, "retail_price": 5.0, "name": "A"},
            {"milepost": 500.0, "retail_price": 4.0, "name": "B"},
            {"milepost": 600.0, "retail_price": 1.0, "name": "C"},
        ]
        plan = optimize_fuel(stations, total_miles=1100.0)
        self.assertTrue(plan["feasible"])
        # B: 10 gal @ $4 = $40;  C: 50 gal @ $1 = $50;  total $90.
        self.assertAlmostEqual(plan["total_cost"], 90.0, places=2)
        self.assertEqual(plan["stops"][0]["name"], "B")
        self.assertAlmostEqual(plan["stops"][0]["gallons"], 10.0, places=2)
        self.assertEqual(plan["stops"][1]["name"], "C")


class ProjectionTests(SimpleTestCase):
    @override_settings(MAX_STATION_DISTANCE_MILES=30.0)
    def test_project_and_cluster(self):
        # Straight east-west route at latitude 40 (lon 0 -> 5).
        coords = [[float(i), 40.0] for i in range(6)]
        stations = [
            {"lat": 40.0, "lon": 2.0, "retail_price": 3.0, "name": "On route"},
            {"lat": 39.0, "lon": 2.5, "retail_price": 2.5, "name": "Far away"},
        ]
        projected = project_stations(coords, stations)
        self.assertEqual(len(projected), 1)
        self.assertEqual(projected[0]["name"], "On route")

    @override_settings(MAX_STATION_DISTANCE_MILES=30.0)
    def test_cluster_keeps_cheapest(self):
        projected = [
            {"milepost": 100.0, "retail_price": 3.0, "name": "Expensive"},
            {"milepost": 100.2, "retail_price": 2.5, "name": "Cheap"},
            {"milepost": 200.0, "retail_price": 2.8, "name": "Other"},
        ]
        merged = _cluster_stations(projected)
        names = [s["name"] for s in merged]
        self.assertEqual(names, ["Cheap", "Other"])


class ParseInterstateExitTests(SimpleTestCase):
    def test_exit_and_interstate(self):
        self.assertEqual(parse_interstate_exit("I-44, EXIT 283 & US-69"), ("44", "283"))

    def test_letter_suffixes(self):
        self.assertEqual(parse_interstate_exit("I-35E, EXIT 45A"), ("35E", "45A"))
        self.assertEqual(parse_interstate_exit("I 95, EXIT 12-B"), ("95", "12B"))

    def test_no_interstate(self):
        self.assertIsNone(parse_interstate_exit("MAIN ST, EXIT 5"))

    def test_no_exit(self):
        self.assertIsNone(parse_interstate_exit("I-10 & MAIN ST"))


class StationGeocodeTests(SimpleTestCase):
    def test_exit_precision(self):
        geo = geocode_station("OK", "Big Cabin", "I-44, EXIT 283 & US-69")
        self.assertEqual(geo["source"], "interstate_exit")
        self.assertAlmostEqual(geo["lat"], 36.565875, places=3)
        self.assertAlmostEqual(geo["lon"], -95.214386, places=3)

    def test_city_fallback(self):
        geo = geocode_station("OK", "Big Cabin", "MAIN ST")
        self.assertEqual(geo["source"], "city_centroid")

    def test_unresolvable(self):
        self.assertIsNone(geocode_station("ON", "Toronto", "whatever"))


class RouteAPITests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()

    def test_missing_params(self):
        resp = self.client.get("/api/v1/route/")
        self.assertEqual(resp.status_code, 400)

    def test_invalid_coords(self):
        resp = self.client.get("/api/v1/route/?start_lat=999&start_lon=0&finish_lat=1&finish_lon=1")
        self.assertEqual(resp.status_code, 400)

    @mock.patch("planner.views.build_fuel_plan")
    def test_valid_coords_response_shape(self, mock_build):
        mock_build.return_value = {
            "route": {"coords": [[-74.0, 40.7], [-74.1, 40.8]], "distance_miles": 10.0},
            "candidates": [{}],
            "plan": {
                "stops": [],
                "total_cost": 0.0,
                "total_gallons": 0.0,
                "total_miles": 10.0,
                "feasible": True,
                "remaining_tank_gallons": 50.0,
            },
        }
        resp = self.client.get(
            "/api/v1/route/?start_lat=40.7&start_lon=-74.0&finish_lat=40.8&finish_lon=-74.1"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["vehicle"]["mpg"], 10)
        self.assertEqual(resp.data["fuel_plan"]["total_miles"], 10.0)
        self.assertEqual(resp.data["route"]["geometry"]["type"], "LineString")


class OptimizeFuelEdgeCaseTests(SimpleTestCase):
    @override_settings(VEHICLE_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_ignores_station_past_destination_short_trip(self):
        # Station at mile 320 is beyond this 300-mile trip and must be ignored
        # (this previously crashed with station=None at the destination).
        stations = [
            {"milepost": 100.0, "retail_price": 3.0, "name": "A"},
            {"milepost": 250.0, "retail_price": 2.0, "name": "B"},
            {"milepost": 320.0, "retail_price": 1.0, "name": "Past"},
        ]
        plan = optimize_fuel(stations, total_miles=300.0)
        self.assertTrue(plan["feasible"])
        self.assertEqual(plan["total_cost"], 0.0)  # starts full, 300 mi range
        self.assertEqual(plan["stops"], [])

    @override_settings(VEHICLE_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_ignores_station_past_destination_long_trip(self):
        stations = [
            {"milepost": 200.0, "retail_price": 2.0, "name": "A"},
            {"milepost": 700.0, "retail_price": 1.0, "name": "B"},  # past 600-mi dest
        ]
        plan = optimize_fuel(stations, total_miles=600.0)
        self.assertTrue(plan["feasible"])
        self.assertEqual([s["name"] for s in plan["stops"]], ["A"])
        self.assertAlmostEqual(plan["total_cost"], 20.0, places=2)

    @override_settings(VEHICLE_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_station_exactly_at_destination(self):
        stations = [{"milepost": 300.0, "retail_price": 1.0, "name": "AtDest"}]
        plan = optimize_fuel(stations, total_miles=300.0)
        self.assertTrue(plan["feasible"])
        self.assertEqual(plan["stops"], [])


class GeocodeFallbackTests(SimpleTestCase):
    def test_parse_city_state(self):
        self.assertEqual(parse_us_city_state("Chicago, IL"), ("IL", "Chicago"))
        self.assertEqual(parse_us_city_state("Chicago, Illinois"), ("IL", "Chicago"))
        self.assertEqual(parse_us_city_state("Chicago, IL, USA"), ("IL", "Chicago"))
        self.assertIsNone(parse_us_city_state("123 Main St, Chicago, IL"))
        self.assertIsNone(parse_us_city_state("Chicago"))

    def test_offline_city_geocode(self):
        res = geocode_place("Chicago, IL")
        self.assertIsNotNone(res)
        lat, lon, name = res
        self.assertAlmostEqual(lat, 41.85, delta=1.0)
        self.assertAlmostEqual(lon, -87.65, delta=1.5)

    def test_failures_are_not_cached(self):
        from planner.geocode import _geocode_cache
        _geocode_cache.clear()
        with mock.patch("planner.geocode._geocode_nominatim", return_value=None):
            self.assertIsNone(geocode_place("Nowhereville, ZZ"))
            self.assertIsNone(geocode_place("Nowhereville, ZZ"))
