"""Management command to load offline US Census Gazetteer places into SQLite."""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from fuelroute.models import Place
from fuelroute.services.csv_loader import CONTIGUOUS_US_STATES, strip_census_suffix

DEFAULT_GAZETTEER_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2025_Gazetteer/2025_Gaz_place_national.zip"
)


def _detect_delimiter(header_line: str) -> str:
    for delim in ("|", "\t", ","):
        if delim in header_line:
            return delim
    return ","


class Command(BaseCommand):
    help = "Load contiguous US + DC places from the US Census Gazetteer Places dataset."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--file",
            dest="file_path",
            default=str(Path(settings.BASE_DIR) / "data" / "us_places_gazetteer.csv"),
            help="Path to local Census Gazetteer CSV/TSV/pipe-delimited file or .zip archive.",
        )
        parser.add_argument(
            "--download",
            action="store_true",
            help="Download the latest US Census Gazetteer Places archive directly from census.gov.",
        )
        parser.add_argument(
            "--url",
            default=DEFAULT_GAZETTEER_URL,
            help="Override URL used with --download.",
        )

    def _read_source_text(self, file_path: Path, download: bool, url: str) -> str:
        if download:
            self.stdout.write(f"Downloading Census Gazetteer Places from {url} ...")
            try:
                resp = requests.get(
                    url,
                    timeout=30,
                    headers={"User-Agent": settings.FUEL_ROUTE_CONFIG["HTTP_USER_AGENT"]},
                )
                resp.raise_for_status()
            except requests.RequestException as exc:
                raise CommandError(f"Failed to download Census Gazetteer data: {exc}") from exc
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                return zf.read(zf.namelist()[0]).decode("utf-8-sig")

        if not file_path.exists():
            raise CommandError(
                f"Places file not found: {file_path}. Pass --download or provide --file."
            )

        if file_path.suffix.lower() == ".zip":
            with zipfile.ZipFile(file_path) as zf:
                return zf.read(zf.namelist()[0]).decode("utf-8-sig")

        return file_path.read_text(encoding="utf-8-sig")

    def handle(self, *args, **options) -> None:
        raw_text = self._read_source_text(
            file_path=Path(options["file_path"]),
            download=options["download"],
            url=options["url"],
        )

        lines = raw_text.splitlines()
        if not lines:
            raise CommandError("Places source file is empty.")

        delimiter = _detect_delimiter(lines[0])
        reader = csv.DictReader(io.StringIO(raw_text), delimiter=delimiter)

        # Deduplicate deterministically by (name, state) keeping higher-priority Census entity types
        # (e.g., "city" beats "CDP" when both share the same base name in a state).
        best_by_key: dict[tuple[str, str], tuple[int, Place]] = {}
        rows_read = 0
        skipped_non_contiguous = 0
        collisions_resolved = 0

        for row in reader:
            rows_read += 1
            # Normalize whitespace around header keys (older Gazetteer files pad INTPTLONG).
            cleaned_row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            state = cleaned_row.get("USPS", "").upper()
            if state not in CONTIGUOUS_US_STATES:
                skipped_non_contiguous += 1
                continue

            raw_name = cleaned_row.get("NAME", "")
            lat_raw = cleaned_row.get("INTPTLAT", "")
            lon_raw = cleaned_row.get("INTPTLONG", "")
            if not raw_name or not lat_raw or not lon_raw:
                continue

            norm_key, display_name, priority = strip_census_suffix(raw_name)
            if not norm_key:
                continue

            place_obj = Place(
                name=norm_key,
                display_name=display_name,
                state=state,
                latitude=float(lat_raw),
                longitude=float(lon_raw),
            )
            key = (norm_key, state)
            existing = best_by_key.get(key)
            if existing is None:
                best_by_key[key] = (priority, place_obj)
            else:
                collisions_resolved += 1
                if priority < existing[0]:
                    best_by_key[key] = (priority, place_obj)

        places_to_upsert = [item[1] for item in best_by_key.values()]

        with transaction.atomic():
            Place.objects.bulk_create(
                places_to_upsert,
                batch_size=1000,
                update_conflicts=True,
                unique_fields=["name", "state"],
                update_fields=["display_name", "latitude", "longitude"],
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Loaded {len(places_to_upsert)} contiguous US + DC places "
                f"(rows_read={rows_read}, non_contiguous_skipped={skipped_non_contiguous}, "
                f"base_name_collisions_resolved={collisions_resolved})."
            )
        )
