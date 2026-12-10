"""Unit tests for geometry math, corridor filtering, and contiguous-US polygon validation."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from fuelroute.services.corridor import find_corridor_stations
from fuelroute.services.geometry import (
    cumulative_route_miles,
    haversine_miles,
    point_to_segment_miles,
)
from fuelroute.services.locations import is_in_contiguous_usa
from fuelroute.services.station_index import StationIndex, StationRecord


class GeometryAndCorridorTests(SimpleTestCase):
    def test_haversine_ny_to_la_distance(self) -> None:
        dist = haversine_miles(40.7128, -74.0060, 34.0522, -118.2437)
        self.assertGreater(dist, 2400.0)
        self.assertLess(dist, 2500.0)

    def test_point_to_segment_miles_perpendicular_and_endpoints(self) -> None:
        # Horizontal segment along lat 35.0 from lon -98.0 to -96.0
        # 1 degree latitude ~ 69.172 miles -> 0.0289 deg ~ 2.0 miles north of midpoint
        dist_mid, t_mid = point_to_segment_miles(
            35.0 + (2.0 / 69.172), -97.0, 35.0, -98.0, 35.0, -96.0
        )
        self.assertAlmostEqual(dist_mid, 2.0, delta=0.05)
        self.assertAlmostEqual(t_mid, 0.5, delta=0.01)

        # Point west of start clamps to t=0
        _, t_start = point_to_segment_miles(35.0, -99.0, 35.0, -98.0, 35.0, -96.0)
        self.assertEqual(t_start, 0.0)

        # Point east of end clamps to t=1
        _, t_end = point_to_segment_miles(35.0, -95.0, 35.0, -98.0, 35.0, -96.0)
        self.assertEqual(t_end, 1.0)

    def test_cumulative_route_miles_normalizes_to_target(self) -> None:
        coords = [[-98.0, 35.0], [-97.0, 35.0], [-96.0, 35.0]]
        cum = cumulative_route_miles(coords, target_total_miles=120.0)
        self.assertEqual(cum[0], 0.0)
        self.assertAlmostEqual(cum[1], 60.0, delta=0.1)
        self.assertAlmostEqual(cum[2], 120.0, delta=1e-6)

    def test_corridor_includes_2mi_excludes_8mi_and_orders_mile_markers(self) -> None:
        # Straight eastbound route along lat 35.0 from lon -100.0 to -96.0 (~226 mi)
        coords = [[-100.0, 35.0], [-98.0, 35.0], [-96.0, 35.0]]
        total_miles = 230.0
        deg_2mi = 2.0 / 69.172
        deg_8mi = 8.0 / 69.172

        records = [
            StationRecord(1, "Near West", "I-40", "W", "OK", 35.0 + deg_2mi, -99.0, Decimal("3.10")),
            StationRecord(2, "Far Mid", "I-40", "M", "OK", 35.0 + deg_8mi, -98.0, Decimal("2.80")),
            StationRecord(3, "Near East", "I-40", "E", "OK", 35.0 - deg_2mi, -97.0, Decimal("3.20")),
        ]
        index = StationIndex(records)

        cands = find_corridor_stations(
            coords, total_miles, corridor_miles=5.0, station_index=index
        )
        self.assertEqual([c.opis_id for c in cands], [1, 3])
        self.assertAlmostEqual(cands[0].distance_from_route_miles, 2.0, delta=0.1)
        self.assertAlmostEqual(cands[1].distance_from_route_miles, 2.0, delta=0.1)
        self.assertLess(cands[0].mile_marker, cands[1].mile_marker)

    def test_contiguous_us_polygon_accepts_us_and_rejects_foreign_border_cities(self) -> None:
        us_points = [
            (40.7128, -74.0060),  # New York, NY
            (34.0522, -118.2437), # Los Angeles, CA
            (42.3314, -83.0458),  # Detroit, MI
            (25.9017, -97.4975),  # Brownsville, TX
            (24.5551, -81.7800),  # Key West, FL
            (32.7157, -117.1611), # San Diego, CA
            (47.6062, -122.3321), # Seattle, WA
            (38.9072, -77.0369),  # Washington, DC
        ]
        for lat, lon in us_points:
            self.assertTrue(is_in_contiguous_usa(lat, lon), f"Expected US point: {(lat, lon)}")

        non_us_points = [
            (43.6532, -79.3832),  # Toronto, ON
            (42.3149, -83.0364),  # Windsor, ON
            (49.2827, -123.1207), # Vancouver, BC
            (45.5017, -73.5673),  # Montreal, QC
            (32.5149, -117.0382), # Tijuana, MX
            (31.6904, -106.4245), # Ciudad Juarez, MX
            (25.8690, -97.5027),  # Matamoros, MX
            (61.2181, -149.9003), # Anchorage, AK
            (21.3069, -157.8583), # Honolulu, HI
            (51.5074, -0.1278),   # London, UK
        ]
        for lat, lon in non_us_points:
            self.assertFalse(is_in_contiguous_usa(lat, lon), f"Expected non-US point: {(lat, lon)}")
