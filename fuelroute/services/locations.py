"""Location resolution (local US places first, optional cached external fallback) and US bounds check."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import timedelta

import requests
from django.conf import settings
from django.utils import timezone

from fuelroute.models import GeocodeCache, Place
from fuelroute.services.csv_loader import (
    CANADIAN_PROVINCES,
    CONTIGUOUS_US_STATES,
    city_lookup_candidates,
    clean_text,
)
from fuelroute.services.exceptions import LocationNotFoundError, OutsideUSAError

logger = logging.getLogger("fuelroute.locations")

_LAT_LON_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
_CITY_STATE_RE = re.compile(
    r"^\s*(.+?)\s*,\s*([A-Za-z][A-Za-z\s\.]+?)(?:\s*,\s*(?:USA|US|United States))?\s*$",
    re.IGNORECASE,
)

NON_CONTIGUOUS_US_STATES: frozenset[str] = frozenset({"AK", "HI", "PR", "VI", "GU", "AS", "MP"})

STATE_NAME_TO_CODE: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    # Canadian provinces (so full names like "Toronto, Ontario" are explicitly flagged outside USA)
    "alberta": "AB", "british columbia": "BC", "manitoba": "MB", "new brunswick": "NB",
    "newfoundland and labrador": "NL", "nova scotia": "NS", "northwest territories": "NT",
    "nunavut": "NU", "ontario": "ON", "prince edward island": "PE", "quebec": "QC",
    "saskatchewan": "SK", "yukon": "YT",
}

# Simplified clockwise polygon tracing the 48 contiguous US states + DC (lon, lat).
# Designed to include US border/coastal cities (San Diego, Seattle, Key West, Maine, Detroit,
# Buffalo, Brownsville, El Paso) while excluding Canadian & Mexican border cities (Toronto,
# Windsor, Vancouver, Montreal, Tijuana, Juarez, Matamoros).
CONTIGUOUS_US_POLYGON: tuple[tuple[float, float], ...] = (
    (-124.85, 48.50),  # NW Washington / Olympic Peninsula
    (-123.15, 49.00),  # Blaine, WA (south of Vancouver 49.28)
    (-95.15, 49.05),   # Lake of the Woods, MN
    (-95.15, 49.40),   # Northwest Angle, MN
    (-94.80, 49.00),
    (-89.50, 48.05),   # Pigeon Point, MN
    (-84.70, 46.60),   # Sault Ste. Marie, MI
    (-83.50, 46.00),   # Lake Huron
    (-82.40, 45.00),   # Lake Huron east of MI thumb
    (-82.42, 43.00),   # Port Huron, MI
    (-82.65, 42.50),   # Lake St. Clair
    (-82.90, 42.36),   # Grosse Pointe / Detroit River
    (-83.03, 42.323),  # Detroit River (north of Windsor 42.3149, -83.0364)
    (-83.14, 42.25),   # Southwest Detroit
    (-83.15, 42.05),   # Western Lake Erie
    (-82.60, 41.70),   # Sandusky / Erie islands
    (-80.50, 42.30),   # Erie, PA
    (-79.05, 42.90),   # Buffalo / Niagara (south of Toronto 43.65, -79.38)
    (-78.90, 43.30),   # Niagara mouth, Lake Ontario
    (-76.50, 43.65),   # Oswego, NY
    (-76.10, 44.30),   # Thousand Islands, NY
    (-74.70, 45.01),   # Massena, NY (south of Montreal 45.50)
    (-71.50, 45.01),   # VT / NH northern border
    (-71.05, 45.30),   # Pittsburg, NH
    (-70.00, 46.40),   # Western Maine
    (-69.25, 47.46),   # Northern Maine tip
    (-67.78, 47.20),   # Madawaska / Van Buren, ME
    (-67.78, 45.70),   # Houlton, ME
    (-66.85, 44.80),   # Eastport, ME
    (-67.50, 43.20),   # Downeast Maine offshore buffer
    (-69.50, 41.20),   # Cape Cod / Nantucket offshore buffer
    (-71.40, 40.50),   # Long Island offshore buffer
    (-73.50, 39.80),   # NJ / NYC offshore buffer
    (-74.60, 38.40),   # Delmarva offshore buffer
    (-75.00, 35.10),   # Outer Banks, NC offshore buffer
    (-78.20, 33.40),   # SC coast offshore buffer
    (-80.40, 31.40),   # GA coast offshore buffer
    (-79.60, 26.80),   # Palm Beach offshore buffer
    (-79.80, 25.00),   # Miami / Keys offshore buffer
    (-82.20, 24.35),   # Key West offshore buffer
    (-83.40, 27.60),   # Gulf coast FL offshore buffer
    (-85.00, 29.30),   # Florida Panhandle offshore buffer
    (-88.50, 29.50),   # Mobile / MS offshore buffer
    (-89.10, 28.70),   # Mississippi River Delta offshore buffer
    (-94.00, 29.10),   # TX/LA Gulf offshore buffer
    (-96.80, 26.00),   # South Padre offshore buffer
    (-97.10, 25.885),  # Brownsville / Boca Chica, TX (north of Matamoros 25.869)
    (-97.55, 25.885),  # Rio Grande lower valley
    (-99.55, 27.55),   # Laredo, TX
    (-100.90, 29.35),  # Del Rio, TX
    (-103.30, 28.95),  # Big Bend, TX
    (-106.45, 31.76),  # El Paso, TX (north of Ciudad Juarez 31.69)
    (-108.22, 31.78),  # New Mexico bootheel north
    (-108.22, 31.33),  # New Mexico bootheel south
    (-111.08, 31.33),  # Nogales, AZ
    (-114.82, 32.50),  # Yuma, AZ
    (-117.15, 32.54),  # San Ysidro / San Diego, CA (north of Tijuana 32.51)
    (-119.20, 33.20),  # Southern CA / Catalina offshore buffer
    (-121.30, 34.40),  # Point Conception offshore buffer
    (-123.30, 37.80),  # SF / Bay Area offshore buffer
    (-125.00, 40.45),  # Northern CA offshore buffer
    (-125.10, 43.00),  # Oregon coast offshore buffer
    (-125.00, 48.50),  # Washington coast offshore buffer
)

_MIN_LON = min(p[0] for p in CONTIGUOUS_US_POLYGON)
_MAX_LON = max(p[0] for p in CONTIGUOUS_US_POLYGON)
_MIN_LAT = min(p[1] for p in CONTIGUOUS_US_POLYGON)
_MAX_LAT = max(p[1] for p in CONTIGUOUS_US_POLYGON)


@dataclass(frozen=True)
class ResolvedLocation:
    input_text: str
    resolved_label: str
    lat: float
    lon: float
    source: str
    external_calls: int = 0


def _point_in_polygon(lon: float, lat: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    """Standard ray-casting point-in-polygon check."""
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / (yj - yi) + xi
        ):
            inside = not inside
        j = i
    return inside


def is_in_contiguous_usa(lat: float, lon: float) -> bool:
    """Return True iff (lat, lon) lies within the 48 contiguous US states + DC."""
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return False
    if not (_MIN_LAT <= lat <= _MAX_LAT and _MIN_LON <= lon <= _MAX_LON):
        return False
    return _point_in_polygon(lon, lat, CONTIGUOUS_US_POLYGON)


def _lookup_local_place(city_raw: str, state_code: str) -> Place | None:
    """Resolve a city + 2-letter state code locally from the Census Place table."""
    candidates = city_lookup_candidates(city_raw)
    if not candidates:
        return None
    matches = {
        place.name: place
        for place in Place.objects.filter(state=state_code, name__in=candidates)
    }
    for key in candidates:
        if key in matches:
            return matches[key]
    return None


def _geocode_via_ors(text: str, timeout: float) -> tuple[float, float, str] | None:
    cfg = settings.FUEL_ROUTE_CONFIG
    api_key = cfg.get("ORS_API_KEY", "")
    if not api_key:
        return None
    url = cfg.get("ORS_GEOCODE_URL", "https://api.heigit.org/pelias/v1/search")
    resp = requests.get(
        url,
        params={
            "api_key": api_key,
            "text": text,
            "boundary.country": "USA",
            "size": 1,
        },
        headers={"User-Agent": cfg["HTTP_USER_AGENT"]},
        timeout=(3.0, timeout),
    )
    resp.raise_for_status()
    features = resp.json().get("features") or []
    if not features:
        return None
    coords = features[0].get("geometry", {}).get("coordinates") or []
    if len(coords) < 2:
        return None
    lon, lat = float(coords[0]), float(coords[1])
    label = features[0].get("properties", {}).get("label") or text
    return lat, lon, label


def _geocode_via_nominatim(text: str, timeout: float) -> tuple[float, float, str] | None:
    cfg = settings.FUEL_ROUTE_CONFIG
    resp = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={
            "q": text,
            "format": "jsonv2",
            "countrycodes": "us",
            "limit": 1,
        },
        headers={"User-Agent": cfg["HTTP_USER_AGENT"]},
        timeout=(3.0, timeout),
    )
    resp.raise_for_status()
    items = resp.json() or []
    if not items:
        return None
    top = items[0]
    return float(top["lat"]), float(top["lon"]), top.get("display_name") or text


def _prune_geocode_cache(max_entries: int) -> None:
    now = timezone.now()
    GeocodeCache.objects.filter(expires_at__lte=now).delete()
    total = GeocodeCache.objects.count()
    if total > max_entries:
        overflow_ids = list(
            GeocodeCache.objects.order_by("created_at").values_list("id", flat=True)[
                : total - max_entries
            ]
        )
        GeocodeCache.objects.filter(id__in=overflow_ids).delete()


def _resolve_via_external_geocoder(text: str, field_name: str) -> ResolvedLocation:
    cfg = settings.FUEL_ROUTE_CONFIG
    fallback = cfg.get("GEOCODER_FALLBACK", "none")
    if fallback == "none":
        raise LocationNotFoundError(
            f"Could not resolve '{text}' in local US places table. "
            "Use 'City, ST' (e.g. 'Dallas, TX') or 'lat,lon'.",
            field=field_name,
        )

    query_key = clean_text(text).lower()
    now = timezone.now()
    cached = GeocodeCache.objects.filter(query_key=query_key, expires_at__gt=now).first()
    if cached is not None:
        if not is_in_contiguous_usa(cached.latitude, cached.longitude):
            raise OutsideUSAError(
                f"Location '{text}' resolves outside the contiguous USA.",
                field=field_name,
            )
        return ResolvedLocation(
            input_text=text,
            resolved_label=cached.resolved_label,
            lat=cached.latitude,
            lon=cached.longitude,
            source=f"cached_{cached.provider}_geocode",
            external_calls=0,
        )

    timeout = float(cfg.get("HTTP_TIMEOUT_SECONDS", 8.0))
    provider_used = fallback
    result = None
    try:
        if fallback == "ors":
            result = _geocode_via_ors(text, timeout)
            if result is None and not cfg.get("ORS_API_KEY"):
                provider_used = "nominatim"
                result = _geocode_via_nominatim(text, timeout)
        elif fallback == "nominatim":
            result = _geocode_via_nominatim(text, timeout)
    except requests.RequestException as exc:
        logger.warning("External geocoder '%s' failed for '%s': %s", provider_used, text, exc)
        raise LocationNotFoundError(
            f"Could not resolve '{text}' locally and external geocoder failed.",
            field=field_name,
        ) from exc

    if result is None:
        raise LocationNotFoundError(
            f"Could not find US location matching '{text}'.",
            field=field_name,
        )

    lat, lon, label = result
    ttl = int(cfg.get("ROUTE_CACHE_TTL_SECONDS", 86400))
    GeocodeCache.objects.update_or_create(
        query_key=query_key,
        defaults={
            "resolved_label": label[:255],
            "latitude": lat,
            "longitude": lon,
            "provider": provider_used,
            "expires_at": now + timedelta(seconds=ttl),
        },
    )
    _prune_geocode_cache(int(cfg.get("ROUTE_CACHE_MAX_ENTRIES", 1000)))

    if not is_in_contiguous_usa(lat, lon):
        raise OutsideUSAError(
            f"Location '{text}' resolves outside the contiguous USA.",
            field=field_name,
        )

    return ResolvedLocation(
        input_text=text,
        resolved_label=label,
        lat=lat,
        lon=lon,
        source=f"{provider_used}_geocode",
        external_calls=1,
    )


def resolve_location(raw_text: str, field_name: str) -> ResolvedLocation:
    """Resolve 'lat,lon', 'City, ST', or free-text US location into coordinates."""
    text = clean_text(raw_text)
    if not text:
        raise LocationNotFoundError(f"Field '{field_name}' cannot be empty.", field=field_name)

    # 1. Direct "lat,lon" coordinates (0 external calls).
    coord_match = _LAT_LON_RE.match(text)
    if coord_match:
        lat = float(coord_match.group(1))
        lon = float(coord_match.group(2))
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise LocationNotFoundError(
                f"Coordinates '{text}' are out of valid latitude/longitude range.",
                field=field_name,
            )
        if not is_in_contiguous_usa(lat, lon):
            raise OutsideUSAError(
                f"Coordinates ({lat:.4f}, {lon:.4f}) are outside the contiguous USA.",
                field=field_name,
            )
        return ResolvedLocation(
            input_text=text,
            resolved_label=f"{lat:.5f}, {lon:.5f}",
            lat=lat,
            lon=lon,
            source="coordinates",
            external_calls=0,
        )

    # 2. Local "City, ST" lookup via US Census Gazetteer Place table (0 external calls).
    city_state_match = _CITY_STATE_RE.match(text)
    if city_state_match:
        city_part = clean_text(city_state_match.group(1))
        region_raw = clean_text(city_state_match.group(2))
        region_code = (
            region_raw.upper()
            if len(region_raw) == 2
            else STATE_NAME_TO_CODE.get(region_raw.lower(), "")
        )

        if region_code in CANADIAN_PROVINCES:
            raise OutsideUSAError(
                f"Location '{text}' is in Canada ({region_code}); only contiguous USA routes are supported.",
                field=field_name,
            )
        if region_code in NON_CONTIGUOUS_US_STATES:
            raise OutsideUSAError(
                f"Location '{text}' ({region_code}) is outside the 48 contiguous US states and DC.",
                field=field_name,
            )
        if region_code in CONTIGUOUS_US_STATES:
            place = _lookup_local_place(city_part, region_code)
            if place is not None:
                return ResolvedLocation(
                    input_text=text,
                    resolved_label=f"{place.display_name}, {place.state}",
                    lat=place.latitude,
                    lon=place.longitude,
                    source="local_places",
                    external_calls=0,
                )

    # 3. Optional cached external geocoder fallback (street addresses or unmatched places).
    return _resolve_via_external_geocoder(text, field_name)
