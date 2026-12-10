"""Unit tests for the pure-Python fuel planner including exact DP equivalence & naive baselines."""

from __future__ import annotations

import random
from decimal import Decimal

from django.test import SimpleTestCase

from fuelroute.services.exceptions import InfeasibleRouteError
from fuelroute.services.fuel_planner import FuelCandidate, plan_fuel_stops


def _cand(opis_id: int, mile: float, price: str, offset: float = 1.0) -> FuelCandidate:
    return FuelCandidate(
        opis_id=opis_id,
        name=f"Station {opis_id}",
        address="I-80",
        city="Testville",
        state="TX",
        lat=32.0,
        lon=-96.0,
        mile_marker=mile,
        distance_from_route_miles=offset,
        price_per_gallon=Decimal(price),
    )


def _exact_dp_cost(
    total_miles: int,
    stations: list[tuple[int, float]],
    *,
    tank: int = 500,
    mpg: int = 10,
) -> float | None:
    """Exact dynamic-programming oracle over integer miles for start_fuel_mode='full'."""
    pts = [(0, 0.0)] + sorted(stations) + [(total_miles, 0.0)]
    n = len(pts)
    inf = 1e18
    dp = [[inf] * (tank + 1) for _ in range(n)]
    dp[0][tank] = 0.0

    for i in range(n - 1):
        mi, pi = pts[i]
        after_buy = dp[i][:]
        if i > 0:
            for f in range(1, tank + 1):
                candidate_cost = after_buy[f - 1] + (pi / mpg)
                if candidate_cost < after_buy[f]:
                    after_buy[f] = candidate_cost
        dist = pts[i + 1][0] - mi
        if dist > tank:
            return None
        for f in range(dist, tank + 1):
            if after_buy[f] < dp[i + 1][f - dist]:
                dp[i + 1][f - dist] = after_buy[f]

    best = min(dp[n - 1])
    return None if best >= inf / 2 else best


def _naive_refuel_every_station_cost(
    total_miles: float,
    cands: list[FuelCandidate],
    *,
    max_range: float = 500.0,
    mpg: float = 10.0,
) -> float:
    """Baseline heuristic: fill to full at every station along the route."""
    fuel = max_range
    pos = 0.0
    cost = 0.0
    for c in sorted(cands, key=lambda x: x.mile_marker):
        dist = c.mile_marker - pos
        fuel -= dist
        pos = c.mile_marker
        need_to_finish = total_miles - pos
        target_fuel = min(max_range, need_to_finish)
        buy = max(0.0, target_fuel - fuel)
        cost += (buy / mpg) * float(c.price_per_gallon)
        fuel += buy
    return cost


class FuelPlannerTests(SimpleTestCase):
    def test_short_trip_under_500_miles_requires_zero_stops(self) -> None:
        cands = [_cand(1, 120.0, "3.10"), _cand(2, 240.0, "2.90")]
        res = plan_fuel_stops(420.0, cands, max_range_miles=500.0, mpg=10.0, start_fuel_mode="full")
        self.assertEqual(res.stops, [])
        self.assertEqual(res.total_fuel_cost_usd, Decimal("0.00"))
        self.assertEqual(res.total_gallons_purchased, Decimal("0.000"))
        self.assertEqual(res.fuel_consumed_gallons, Decimal("42.000"))

    def test_zero_distance_trip_returns_zero_cost(self) -> None:
        res = plan_fuel_stops(0.0, [], max_range_miles=500.0, mpg=10.0)
        self.assertEqual(res.stops, [])
        self.assertEqual(res.total_fuel_cost_usd, Decimal("0.00"))

    def test_1200_mile_trip_respects_500_mile_gaps(self) -> None:
        cands = [
            _cand(1, 300.0, "3.20"),
            _cand(2, 600.0, "3.10"),
            _cand(3, 900.0, "3.30"),
        ]
        res = plan_fuel_stops(1200.0, cands, max_range_miles=500.0, mpg=10.0)
        self.assertGreaterEqual(len(res.stops), 2)

        points = [0.0] + [s.mile_marker for s in res.stops] + [1200.0]
        for a, b in zip(points, points[1:]):
            self.assertLessEqual(b - a, 500.0)

        # Total purchased + free 50 gal == 120 gal
        self.assertEqual(res.total_gallons_purchased, Decimal("70.000"))
        self.assertEqual(res.total_fuel_cost_usd, sum(s.cost_usd for s in res.stops))

    def test_skips_expensive_station_to_reach_cheaper_ahead(self) -> None:
        # Finish at 800. Free fuel gets us to mile 450 (cheaper $2.50) bypassing mile 200 ($4.50).
        cands = [
            _cand(1, 200.0, "4.50"),
            _cand(2, 450.0, "2.50"),
        ]
        res = plan_fuel_stops(800.0, cands, max_range_miles=500.0, mpg=10.0)
        self.assertEqual([s.opis_id for s in res.stops], [2])
        # Arrive at mile 450 with 50 miles free fuel; need 350 to finish -> buy 300 miles = 30 gal @ $2.50 = $75.00
        self.assertEqual(res.stops[0].gallons_purchased, Decimal("30.000"))
        self.assertEqual(res.total_fuel_cost_usd, Decimal("75.00"))

    def test_fills_up_at_cheap_station_before_expensive_stretch(self) -> None:
        # Finish at 1000. Mile 400 is cheap ($2.00), mile 700 is expensive ($5.00).
        # Optimal: arrive at 400 with 100 free fuel, fill tank completely (+400 miles = 40 gal @ $2.00 = $80),
        # drive to 700 (arrive with 200 fuel), buy only 100 miles (10 gal @ $5.00 = $50) to reach 1000. Total = $130.
        cands = [
            _cand(1, 400.0, "2.00"),
            _cand(2, 700.0, "5.00"),
        ]
        res = plan_fuel_stops(1000.0, cands, max_range_miles=500.0, mpg=10.0)
        self.assertEqual([s.opis_id for s in res.stops], [1, 2])
        self.assertEqual(res.stops[0].gallons_purchased, Decimal("40.000"))
        self.assertEqual(res.stops[1].gallons_purchased, Decimal("10.000"))
        self.assertEqual(res.total_fuel_cost_usd, Decimal("130.00"))

    def test_deduplicates_colocated_stations_and_avoids_redundant_equal_price_stops(self) -> None:
        cands = [
            _cand(1, 300.0, "3.50"),
            _cand(2, 300.0, "2.90"),  # Same mile marker, cheaper -> must win
            _cand(3, 550.0, "2.90"),  # Intermediate equal price
            _cand(4, 750.0, "2.90"),  # Farthest equal price within 500 mi of mile 300
        ]
        res = plan_fuel_stops(1100.0, cands, max_range_miles=500.0, mpg=10.0)
        # Should jump 300 -> 750 directly without stopping at 550
        self.assertEqual([s.opis_id for s in res.stops], [2, 4])
        self.assertEqual(res.total_gallons_purchased, Decimal("60.000"))
        self.assertEqual(res.total_fuel_cost_usd, Decimal("174.00"))

    def test_empty_start_mode_buys_initial_fuel_and_errors_if_missing(self) -> None:
        cands = [
            _cand(1, 5.0, "3.00"),
            _cand(2, 400.0, "2.80"),
        ]
        res = plan_fuel_stops(
            700.0,
            cands,
            max_range_miles=500.0,
            mpg=10.0,
            start_fuel_mode="empty",
            start_empty_radius_miles=10.0,
        )
        self.assertEqual(res.total_gallons_purchased, Decimal("70.000"))
        self.assertEqual([s.opis_id for s in res.stops], [1, 2])

        with self.assertRaises(InfeasibleRouteError):
            plan_fuel_stops(
                700.0,
                [_cand(2, 50.0, "3.00")],
                start_fuel_mode="empty",
                start_empty_radius_miles=10.0,
            )

    def test_infeasible_gap_raises_error_with_interval(self) -> None:
        cands = [_cand(1, 200.0, "3.10"), _cand(2, 850.0, "3.10")]
        with self.assertRaises(InfeasibleRouteError) as ctx:
            plan_fuel_stops(1000.0, cands, max_range_miles=500.0, mpg=10.0, corridor_miles=5.0)
        self.assertEqual(ctx.exception.gap_start_mile, 200.0)
        self.assertEqual(ctx.exception.gap_end_mile, 850.0)

    def test_randomized_equivalence_against_exact_dp_oracle(self) -> None:
        rng = random.Random(2026)
        for _ in range(100):
            total_miles = rng.randint(520, 2000)
            count = rng.randint(4, 14)
            miles = sorted(rng.sample(range(10, total_miles - 10), count))
            prices = [
                Decimal(str(rng.choice([2.50, 2.75, 3.00, 3.00, 3.25, 3.50, 4.10])))
                for _ in range(count)
            ]
            cands = [_cand(i, float(m), str(p)) for i, (m, p) in enumerate(zip(miles, prices))]
            dp_opt = _exact_dp_cost(total_miles, [(m, float(p)) for m, p in zip(miles, prices)])

            if dp_opt is None:
                with self.assertRaises(InfeasibleRouteError):
                    plan_fuel_stops(float(total_miles), cands, max_range_miles=500.0, mpg=10.0)
            else:
                greedy = plan_fuel_stops(float(total_miles), cands, max_range_miles=500.0, mpg=10.0)
                greedy_unrounded = sum(
                    float(s.gallons_purchased) * float(s.price_per_gallon_usd)
                    for s in greedy.stops
                )
                self.assertAlmostEqual(greedy_unrounded, dp_opt, delta=0.05)

    def test_beats_naive_refuel_every_station_baseline(self) -> None:
        cands = [
            _cand(1, 150.0, "4.20"),
            _cand(2, 350.0, "2.80"),
            _cand(3, 600.0, "4.50"),
            _cand(4, 850.0, "2.75"),
            _cand(5, 1100.0, "4.60"),
        ]
        optimal = plan_fuel_stops(1300.0, cands, max_range_miles=500.0, mpg=10.0)
        naive_cost = _naive_refuel_every_station_cost(1300.0, cands, max_range=500.0, mpg=10.0)
        self.assertLess(float(optimal.total_fuel_cost_usd), naive_cost)
