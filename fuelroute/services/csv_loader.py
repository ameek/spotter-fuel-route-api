"""Pure-Python CSV cleaning, deduplication, and Census place-name normalization."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
from typing import Iterable, Mapping

CANADIAN_PROVINCES: frozenset[str] = frozenset(
    {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
)

CONTIGUOUS_US_STATES: frozenset[str] = frozenset(
    {
        "AL", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA",
        "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA",
        "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM",
        "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD",
        "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    }
)

# Census Gazetteer suffixes ordered by priority (lower rank wins on base-name collision).
CENSUS_PLACE_SUFFIXES: tuple[tuple[str, int], ...] = (
    (" city", 1),
    (" city (balance)", 1),
    (" municipality", 2),
    (" consolidated government (balance)", 2),
    (" unified government (balance)", 2),
    (" metro government (balance)", 2),
    (" metropolitan government (balance)", 2),
    (" urban county", 2),
    (" town", 3),
    (" village", 4),
    (" borough", 5),
    (" plantation", 6),
    (" cdp", 7),
)

PRICE_QUANT = Decimal("0.00001")
VALID_PRICE_STRATEGIES = frozenset({"min", "median", "mean"})

_WHITESPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s-]")

_PREFIX_EXPANSIONS: tuple[tuple[str, str], ...] = (
    ("st. ", "saint "),
    ("st ", "saint "),
    ("ste. ", "sainte "),
    ("ste ", "sainte "),
    ("ft. ", "fort "),
    ("ft ", "fort "),
    ("mt. ", "mount "),
    ("mt ", "mount "),
    ("n. ", "north "),
    ("n ", "north "),
    ("no. ", "north "),
    ("no ", "north "),
    ("s. ", "south "),
    ("s ", "south "),
    ("so. ", "south "),
    ("so ", "south "),
    ("e. ", "east "),
    ("e ", "east "),
    ("w. ", "west "),
    ("w ", "west "),
    ("pt. ", "port "),
    ("pt ", "port "),
)


@dataclass(frozen=True)
class CleanedStationRecord:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    rack_id: int | None
    price: Decimal
    price_min: Decimal
    price_median: Decimal
    price_max: Decimal
    price_row_count: int


@dataclass(frozen=True)
class AggregationSummary:
    rows_read: int
    canada_skipped: int
    unique_stations: int
    duplicates_collapsed: int
    records: list[CleanedStationRecord]


def clean_text(value: str | None) -> str:
    """Strip surrounding whitespace, collapse internal runs, and fix known mojibake."""
    if not value:
        return ""
    cleaned = value.replace("â€™", "'").replace("â€˜", "'").replace("â€“", "-")
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def strip_census_suffix(raw_name: str) -> tuple[str, str, int]:
    """Strip Census Gazetteer LSAD suffix and return (normalized_key, display_name, priority)."""
    cleaned = clean_text(raw_name)
    lower = cleaned.lower()
    for suffix, priority in CENSUS_PLACE_SUFFIXES:
        if lower.endswith(suffix):
            base_display = cleaned[: len(cleaned) - len(suffix)].strip()
            return normalize_place_key(base_display), base_display, priority
    return normalize_place_key(cleaned), cleaned, 8


def normalize_place_key(city: str) -> str:
    """Normalize a city/place string into a canonical lowercase lookup key."""
    text = clean_text(city).lower()
    text = text.replace(".", " ").replace("'", "").replace("’", "")
    text = _PUNCT_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text


def city_lookup_candidates(city: str) -> list[str]:
    """Return ordered candidate normalized keys for matching a CSV city against Place."""
    cleaned = clean_text(city)
    primary = normalize_place_key(cleaned)
    candidates: list[str] = []

    def _add(val: str) -> None:
        if val and val not in candidates:
            candidates.append(val)

    _add(primary)

    # Expand common directional and title abbreviations (e.g., "St. Louis" -> "saint louis").
    lower = cleaned.lower()
    for abbr, full in _PREFIX_EXPANSIONS:
        if lower.startswith(abbr):
            _add(normalize_place_key(full + cleaned[len(abbr):]))

    # Reverse expansions (e.g., "Saint Charles" -> "st charles", "Fort Worth" -> "ft worth").
    for abbr, full in (("st ", "saint "), ("ft ", "fort "), ("mt ", "mount ")):
        if primary.startswith(full):
            _add(abbr + primary[len(full):])

    # Hyphen <-> space variants (e.g., "Winston-Salem" <-> "winston salem").
    if "-" in primary:
        _add(primary.replace("-", " "))
        _add(primary.replace("-", ""))

    # Strip trailing parenthetical qualifiers like "Township" or "Twp".
    for tail in (" township", " twp", " city", " town", " village", " boro", " borough"):
        if primary.endswith(tail):
            _add(primary[: -len(tail)].strip())

    return candidates


def _pick_deterministic_text(values: list[str]) -> str:
    """Pick the longest non-empty cleaned value, breaking ties alphabetically."""
    non_empty = [v for v in values if v]
    if not non_empty:
        return ""
    return sorted(non_empty, key=lambda v: (-len(v), v))[0]


def _quantize_price(value: Decimal) -> Decimal:
    return value.quantize(PRICE_QUANT, rounding=ROUND_HALF_UP)


def aggregate_station_rows(
    rows: Iterable[Mapping[str, str]],
    price_strategy: str = "min",
    keep_canada: bool = False,
) -> AggregationSummary:
    """Clean, filter, and deduplicate OPIS CSV rows by OPIS Truckstop ID."""
    strategy = price_strategy.strip().lower()
    if strategy not in VALID_PRICE_STRATEGIES:
        raise ValueError(
            f"Unsupported price_strategy '{price_strategy}'. "
            f"Expected one of {sorted(VALID_PRICE_STRATEGIES)}."
        )

    rows_read = 0
    canada_skipped = 0
    grouped: dict[int, list[dict]] = defaultdict(list)

    for raw_row in rows:
        rows_read += 1
        state = clean_text(raw_row.get("State")).upper()
        if not keep_canada and state in CANADIAN_PROVINCES:
            canada_skipped += 1
            continue

        opis_id = int(clean_text(raw_row.get("OPIS Truckstop ID")))
        rack_raw = clean_text(raw_row.get("Rack ID"))
        rack_id = int(rack_raw) if rack_raw else None
        price = Decimal(clean_text(raw_row.get("Retail Price")))

        grouped[opis_id].append(
            {
                "name": clean_text(raw_row.get("Truckstop Name")),
                "address": clean_text(raw_row.get("Address")),
                "city": clean_text(raw_row.get("City")),
                "state": state,
                "rack_id": rack_id,
                "price": price,
            }
        )

    records: list[CleanedStationRecord] = []
    duplicates_collapsed = 0

    for opis_id in sorted(grouped):
        entries = grouped[opis_id]
        if len(entries) > 1:
            duplicates_collapsed += len(entries) - 1

        prices = [entry["price"] for entry in entries]
        p_min = _quantize_price(min(prices))
        p_max = _quantize_price(max(prices))
        p_median = _quantize_price(Decimal(str(median(prices))))
        p_mean = _quantize_price(sum(prices) / Decimal(len(prices)))

        if strategy == "min":
            chosen_price = p_min
        elif strategy == "median":
            chosen_price = p_median
        else:
            chosen_price = p_mean

        records.append(
            CleanedStationRecord(
                opis_id=opis_id,
                name=_pick_deterministic_text([e["name"] for e in entries]),
                address=_pick_deterministic_text([e["address"] for e in entries]),
                city=_pick_deterministic_text([e["city"] for e in entries]),
                state=entries[0]["state"],
                rack_id=entries[0]["rack_id"],
                price=chosen_price,
                price_min=p_min,
                price_median=p_median,
                price_max=p_max,
                price_row_count=len(entries),
            )
        )

    return AggregationSummary(
        rows_read=rows_read,
        canada_skipped=canada_skipped,
        unique_stations=len(records),
        duplicates_collapsed=duplicates_collapsed,
        records=records,
    )
