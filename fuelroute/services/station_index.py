"""In-memory spatial grid index over geocoded US fuel stations."""

from __future__ import annotations

import math
import threading
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from fuelroute.models import Station


@dataclass(frozen=True)
class StationRecord:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    lat: float
    lon: float
    price: Decimal


class StationIndex:
    """Immutable 1-degree x 1-degree spatial grid of geocoded stations."""

    def __init__(self, records: list[StationRecord]):
        self.records: tuple[StationRecord, ...] = tuple(records)
        buckets: dict[tuple[int, int], list[StationRecord]] = defaultdict(list)
        for rec in records:
            cell = (math.floor(rec.lat), math.floor(rec.lon))
            buckets[cell].append(rec)
        self.grid: dict[tuple[int, int], tuple[StationRecord, ...]] = {
            cell: tuple(items) for cell, items in buckets.items()
        }

    def __len__(self) -> int:
        return len(self.records)


_index_lock = threading.Lock()
_cached_index: StationIndex | None = None
_cached_station_count: int | None = None


def clear_station_index() -> None:
    """Clear the cached in-memory StationIndex (useful in tests or after reload)."""
    global _cached_index, _cached_station_count
    with _index_lock:
        _cached_index = None
        _cached_station_count = None


def get_station_index() -> StationIndex:
    """Return the in-memory StationIndex, refreshing if the geocoded DB count changed."""
    global _cached_index, _cached_station_count

    current_count = Station.objects.filter(
        latitude__isnull=False, longitude__isnull=False
    ).count()

    with _index_lock:
        if _cached_index is not None and _cached_station_count == current_count:
            return _cached_index

        rows = Station.objects.filter(
            latitude__isnull=False, longitude__isnull=False
        ).values_list(
            "opis_id",
            "name",
            "address",
            "city",
            "state",
            "latitude",
            "longitude",
            "price",
        )
        records = [
            StationRecord(
                opis_id=opis_id,
                name=name,
                address=address,
                city=city,
                state=state,
                lat=lat,
                lon=lon,
                price=price,
            )
            for opis_id, name, address, city, state, lat, lon, price in rows
        ]
        _cached_index = StationIndex(records)
        _cached_station_count = current_count
        return _cached_index
