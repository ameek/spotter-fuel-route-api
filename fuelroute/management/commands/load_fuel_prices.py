"""Management command to clean, deduplicate, geocode, and load OPIS fuel prices."""

from __future__ import annotations

import csv
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from fuelroute.models import Place, Station
from fuelroute.services.csv_loader import (
    aggregate_station_rows,
    city_lookup_candidates,
)


class Command(BaseCommand):
    help = "Load OPIS fuel stations from CSV, deduplicate by OPIS ID, and attach offline coordinates."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "csv_path",
            nargs="?",
            default=str(Path(settings.BASE_DIR) / "data" / "fuel-prices-for-be-assessment.csv"),
            help="Path to the OPIS fuel prices CSV file.",
        )
        parser.add_argument(
            "--price-strategy",
            choices=["min", "median", "mean"],
            default=settings.FUEL_ROUTE_CONFIG["PRICE_STRATEGY"],
            help="Price selection strategy when an OPIS Truckstop ID has multiple rows.",
        )
        parser.add_argument(
            "--keep-canada",
            action="store_true",
            help="Include Canadian province rows instead of skipping them.",
        )

    def handle(self, *args, **options) -> None:
        csv_path = Path(options["csv_path"])
        if not csv_path.exists():
            raise CommandError(f"CSV file not found: {csv_path}")

        place_lookup: dict[tuple[str, str], tuple[float, float]] = {
            (name, state): (lat, lon)
            for name, state, lat, lon in Place.objects.values_list(
                "name", "state", "latitude", "longitude"
            )
        }
        if not place_lookup:
            self.stderr.write(
                self.style.WARNING(
                    "Place table is empty. Run 'python manage.py load_us_places' first "
                    "to attach offline coordinates to stations."
                )
            )

        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            summary = aggregate_station_rows(
                reader,
                price_strategy=options["price_strategy"],
                keep_canada=options["keep_canada"],
            )

        stations_to_upsert: list[Station] = []
        geocoded_count = 0
        unmatched_count = 0

        for rec in summary.records:
            coords = None
            for candidate_key in city_lookup_candidates(rec.city):
                coords = place_lookup.get((candidate_key, rec.state))
                if coords is not None:
                    break

            if coords is not None:
                lat, lon = coords
                geocode_source = "census_place"
                geocoded_count += 1
            else:
                lat, lon = None, None
                geocode_source = ""
                unmatched_count += 1

            stations_to_upsert.append(
                Station(
                    opis_id=rec.opis_id,
                    name=rec.name,
                    address=rec.address,
                    city=rec.city,
                    state=rec.state,
                    rack_id=rec.rack_id,
                    price=rec.price,
                    price_min=rec.price_min,
                    price_median=rec.price_median,
                    price_max=rec.price_max,
                    price_row_count=rec.price_row_count,
                    latitude=lat,
                    longitude=lon,
                    geocode_source=geocode_source,
                )
            )

        with transaction.atomic():
            Station.objects.bulk_create(
                stations_to_upsert,
                batch_size=1000,
                update_conflicts=True,
                unique_fields=["opis_id"],
                update_fields=[
                    "name",
                    "address",
                    "city",
                    "state",
                    "rack_id",
                    "price",
                    "price_min",
                    "price_median",
                    "price_max",
                    "price_row_count",
                    "latitude",
                    "longitude",
                    "geocode_source",
                ],
            )

        match_pct = (
            (geocoded_count / summary.unique_stations) * 100.0 if summary.unique_stations else 0.0
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Fuel prices loaded (strategy={options['price_strategy']}): "
                f"rows_read={summary.rows_read}, "
                f"canada_skipped={summary.canada_skipped}, "
                f"unique_stations={summary.unique_stations}, "
                f"duplicates_collapsed={summary.duplicates_collapsed}, "
                f"geocoded={geocoded_count} ({match_pct:.1f}%), "
                f"unmatched={unmatched_count}."
            )
        )
