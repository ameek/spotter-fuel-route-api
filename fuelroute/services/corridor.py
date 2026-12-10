"""Segment-indexed corridor filter extracting stations within CORRIDOR_MILES of a route."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Sequence

from fuelroute.services.fuel_planner import FuelCandidate
from fuelroute.services.geometry import (
    MILES_PER_DEGREE_LAT,
    cumulative_route_miles,
    point_to_segment_miles,
)
from fuelroute.services.station_index import StationIndex, get_station_index


def find_corridor_stations(
    coords_lon_lat: Sequence[Sequence[float]],
    total_distance_miles: float,
    *,
    corridor_miles: float = 5.0,
    station_index: StationIndex | None = None,
) -> list[FuelCandidate]:
    """Find all geocoded stations within corridor_miles of the route polyline.

    Indexes polyline segments into 1-degree floor grid cells (with cos(lat)-adjusted
    longitude margins) so each station is evaluated only against locally nearby segments.
    """
    if len(coords_lon_lat) < 2 or total_distance_miles <= 0.0:
        return []

    index = station_index if station_index is not None else get_station_index()
    if not index.grid:
        return []

    cum_miles = cumulative_route_miles(coords_lon_lat, target_total_miles=total_distance_miles)
    lat_margin = corridor_miles / MILES_PER_DEGREE_LAT

    # Map 1-degree grid cells to local segments: (seg_idx, alat, alon, blat, blon, min_lat, max_lat, min_lon, max_lon)
    cell_segments: dict[tuple[int, int], list[tuple[int, float, float, float, float, float, float, float, float]]] = defaultdict(list)

    for seg_idx in range(len(coords_lon_lat) - 1):
        alon, alat = coords_lon_lat[seg_idx][0], coords_lon_lat[seg_idx][1]
        blon, blat = coords_lon_lat[seg_idx + 1][0], coords_lon_lat[seg_idx + 1][1]

        mid_lat_rad = math.radians((alat + blat) * 0.5)
        cos_lat = max(math.cos(mid_lat_rad), 0.2)
        lon_margin = corridor_miles / (MILES_PER_DEGREE_LAT * cos_lat)

        min_lat = min(alat, blat) - lat_margin
        max_lat = max(alat, blat) + lat_margin
        min_lon = min(alon, blon) - lon_margin
        max_lon = max(alon, blon) + lon_margin

        seg_tuple = (seg_idx, alat, alon, blat, blon, min_lat, max_lat, min_lon, max_lon)

        for cell_lat in range(math.floor(min_lat), math.floor(max_lat) + 1):
            for cell_lon in range(math.floor(min_lon), math.floor(max_lon) + 1):
                cell = (cell_lat, cell_lon)
                if cell in index.grid:
                    cell_segments[cell].append(seg_tuple)

    candidates: list[FuelCandidate] = []
    for cell, segments in cell_segments.items():
        for station in index.grid[cell]:
            slat = station.lat
            slon = station.lon
            best_dist = corridor_miles + 1.0
            best_mile = 0.0

            for seg_idx, alat, alon, blat, blon, min_lat, max_lat, min_lon, max_lon in segments:
                if not (min_lat <= slat <= max_lat and min_lon <= slon <= max_lon):
                    continue
                dist, t = point_to_segment_miles(slat, slon, alat, alon, blat, blon)
                if dist < best_dist:
                    best_dist = dist
                    seg_start_mile = cum_miles[seg_idx]
                    seg_len_mile = cum_miles[seg_idx + 1] - seg_start_mile
                    best_mile = seg_start_mile + t * seg_len_mile

            if best_dist <= corridor_miles:
                candidates.append(
                    FuelCandidate(
                        opis_id=station.opis_id,
                        name=station.name,
                        address=station.address,
                        city=station.city,
                        state=station.state,
                        lat=slat,
                        lon=slon,
                        mile_marker=best_mile,
                        distance_from_route_miles=best_dist,
                        price_per_gallon=station.price,
                    )
                )

    candidates.sort(key=lambda c: (c.mile_marker, c.price_per_gallon, c.opis_id))
    return candidates
