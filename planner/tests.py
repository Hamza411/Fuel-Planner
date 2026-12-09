from django.test import SimpleTestCase, override_settings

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
