"""Unit tests for OPIS CSV cleaning, deduplication, and offline management commands."""

from __future__ import annotations

import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from fuelroute.models import Place, Station
from fuelroute.services.csv_loader import (
    aggregate_station_rows,
    city_lookup_candidates,
    clean_text,
    strip_census_suffix,
)


class CsvLoaderUnitTests(TestCase):
    def test_clean_text_strips_whitespace_and_fixes_mojibake(self) -> None:
        self.assertEqual(clean_text("  New Castle            "), "New Castle")
        self.assertEqual(
            clean_text("Stuckeyâ€™s Travel Center West "),
            "Stuckey's Travel Center West",
        )

    def test_strip_census_suffix_and_priority(self) -> None:
        key_city, disp_city, prio_city = strip_census_suffix("Springfield city")
        key_cdp, disp_cdp, prio_cdp = strip_census_suffix("Springfield CDP")
        self.assertEqual(key_city, "springfield")
        self.assertEqual(disp_city, "Springfield")
        self.assertEqual(key_cdp, "springfield")
        self.assertEqual(disp_cdp, "Springfield")
        self.assertLess(prio_city, prio_cdp)

    def test_city_lookup_candidates_expands_prefixes(self) -> None:
        self.assertIn("saint louis", city_lookup_candidates("St. Louis"))
        self.assertIn("fort worth", city_lookup_candidates("Ft. Worth"))
        self.assertIn("north little rock", city_lookup_candidates("N. Little Rock"))

    def test_aggregate_excludes_canada_and_collapses_duplicates(self) -> None:
        rows = [
            {
                "OPIS Truckstop ID": "20",
                "Truckstop Name": "PILOT #1243",
                "Address": "I-8, EXIT 119",
                "City": "Gila Bend   ",
                "State": "AZ",
                "Rack ID": "930",
                "Retail Price": "3.999",
            },
            {
                "OPIS Truckstop ID": "20",
                "Truckstop Name": "PILOT TRAVEL CENTER #1243",
                "Address": "I-8, EXIT 119 & SR-85",
                "City": "Gila Bend",
                "State": "AZ",
                "Rack ID": "930",
                "Retail Price": "3.799",
            },
            {
                "OPIS Truckstop ID": "20",
                "Truckstop Name": "PILOT #1243",
                "Address": "I-8, EXIT 119",
                "City": "Gila Bend",
                "State": "AZ",
                "Rack ID": "930",
                "Retail Price": "3.899",
            },
            {
                "OPIS Truckstop ID": "999",
                "Truckstop Name": "TORONTO TRUCK STOP",
                "Address": "HWY 401",
                "City": "Toronto",
                "State": "ON",
                "Rack ID": "10",
                "Retail Price": "4.599",
            },
        ]

        min_summary = aggregate_station_rows(rows, price_strategy="min", keep_canada=False)
        self.assertEqual(min_summary.rows_read, 4)
        self.assertEqual(min_summary.canada_skipped, 1)
        self.assertEqual(min_summary.unique_stations, 1)
        self.assertEqual(min_summary.duplicates_collapsed, 2)
        rec = min_summary.records[0]
        self.assertEqual(rec.name, "PILOT TRAVEL CENTER #1243")
        self.assertEqual(rec.address, "I-8, EXIT 119 & SR-85")
        self.assertEqual(rec.city, "Gila Bend")
        self.assertEqual(rec.price, Decimal("3.79900"))
        self.assertEqual(rec.price_min, Decimal("3.79900"))
        self.assertEqual(rec.price_median, Decimal("3.89900"))
        self.assertEqual(rec.price_max, Decimal("3.99900"))
        self.assertEqual(rec.price_row_count, 3)

        median_summary = aggregate_station_rows(rows, price_strategy="median", keep_canada=False)
        self.assertEqual(median_summary.records[0].price, Decimal("3.89900"))

        mean_summary = aggregate_station_rows(rows, price_strategy="mean", keep_canada=True)
        self.assertEqual(mean_summary.unique_stations, 2)
        self.assertEqual(mean_summary.canada_skipped, 0)
        self.assertEqual(mean_summary.records[0].price, Decimal("3.89900"))

    def test_management_commands_idempotent_with_fixture_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            places_file = Path(tmp) / "places.csv"
            places_file.write_text(
                "USPS|NAME|INTPTLAT|INTPTLONG\n"
                "TX|Dallas city|32.7767|-96.7970\n"
                "TX|Dallas CDP|32.7000|-96.7000\n"
                "AK|Anchorage municipality|61.2181|-149.9003\n",
                encoding="utf-8",
            )
            prices_file = Path(tmp) / "prices.csv"
            prices_file.write_text(
                "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
                "101,STUCKEYâ€™S FUEL,I-35 EXIT 1,Dallas   ,TX,10,3.159\n"
                "101,STUCKEYâ€™S FUEL CENTER,I-35 EXIT 1,Dallas,TX,10,3.059\n"
                "202,CANADA STOP,HWY 1,Toronto,ON,20,4.559\n",
                encoding="utf-8",
            )

            out = StringIO()
            call_command("load_us_places", file=str(places_file), stdout=out)
            self.assertEqual(Place.objects.count(), 1)
            dallas = Place.objects.get(name="dallas", state="TX")
            self.assertAlmostEqual(dallas.latitude, 32.7767, places=4)

            call_command("load_fuel_prices", str(prices_file), stdout=out)
            call_command("load_fuel_prices", str(prices_file), stdout=out)
            self.assertEqual(Station.objects.count(), 1)
            st = Station.objects.get(opis_id=101)
            self.assertEqual(st.name, "STUCKEY'S FUEL CENTER")
            self.assertEqual(st.price, Decimal("3.05900"))
            self.assertEqual(st.geocode_source, "census_place")
            self.assertAlmostEqual(st.latitude, 32.7767, places=4)
