"""Pure-Python spherical and local-planar geometry helpers (zero Django dependencies)."""

from __future__ import annotations

import math
from typing import Sequence

EARTH_RADIUS_MILES = 3958.7613
MILES_PER_DEGREE_LAT = 69.172


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 points in statute miles."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    sin_dphi = math.sin(d_phi * 0.5)
    sin_dlam = math.sin(d_lambda * 0.5)
    a = sin_dphi * sin_dphi + math.cos(phi1) * math.cos(phi2) * sin_dlam * sin_dlam
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_MILES * c


def cumulative_route_miles(
    coords_lon_lat: Sequence[Sequence[float]],
    target_total_miles: float | None = None,
) -> list[float]:
    """Return cumulative mile markers along a [lon, lat] polyline.

    When target_total_miles is supplied (e.g. from the routing provider), markers are
    proportionally scaled so the endpoint matches the provider's road distance exactly.
    """
    if not coords_lon_lat:
        return []

    cumulative = [0.0]
    total = 0.0
    prev_lon, prev_lat = coords_lon_lat[0][0], coords_lon_lat[0][1]

    for idx in range(1, len(coords_lon_lat)):
        lon, lat = coords_lon_lat[idx][0], coords_lon_lat[idx][1]
        total += haversine_miles(prev_lat, prev_lon, lat, lon)
        cumulative.append(total)
        prev_lon, prev_lat = lon, lat

    if target_total_miles is not None and target_total_miles > 0.0 and total > 0.0:
        scale = target_total_miles / total
        cumulative = [m * scale for m in cumulative]

    return cumulative


def point_to_segment_miles(
    plat: float,
    plon: float,
    alat: float,
    alon: float,
    blat: float,
    blon: float,
) -> tuple[float, float]:
    """Return (distance_miles, t) from point P to segment A->B using local equirectangular projection.

    Parameter t is clamped to [0.0, 1.0] representing the closest projection fraction along A->B.
    """
    mid_lat_rad = math.radians((alat + blat) * 0.5)
    kx = MILES_PER_DEGREE_LAT * math.cos(mid_lat_rad)
    ky = MILES_PER_DEGREE_LAT

    ax = 0.0
    ay = 0.0
    bx = (blon - alon) * kx
    by = (blat - alat) * ky
    px = (plon - alon) * kx
    py = (plat - alat) * ky

    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy

    if seg_len_sq <= 1e-12:
        return math.hypot(px, py), 0.0

    t = (px * dx + py * dy) / seg_len_sq
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0

    closest_x = ax + t * dx
    closest_y = ay + t * dy
    return math.hypot(px - closest_x, py - closest_y), t
