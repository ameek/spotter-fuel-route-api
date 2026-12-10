"""External routing providers (OpenRouteService + OSRM fallback) with SQLite route cache."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import timedelta

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from fuelroute.models import RouteCache
from fuelroute.services.exceptions import (
    RouteNotFoundError,
    RoutingProviderError,
    RoutingProviderUnavailableError,
)
from fuelroute.services.locations import ResolvedLocation

logger = logging.getLogger("fuelroute.routing")

METERS_PER_MILE = 1609.344
ORS_COOLDOWN_CACHE_KEY = "fuelroute:ors_cooldown_active"


@dataclass(frozen=True)
class RouteResult:
    distance_miles: float
    duration_hours: float
    coordinates_lon_lat: list[list[float]]
    provider: str
    cached: bool
    external_calls: int


class BaseRouteProvider:
    name: str = "base"

    def get_route(
        self,
        start_lat: float,
        start_lon: float,
        end_lat: float,
        end_lon: float,
    ) -> RouteResult:
        raise NotImplementedError


class OpenRouteServiceProvider(BaseRouteProvider):
    """OpenRouteService Directions V2 (GeoJSON output, free API key)."""

    name = "openrouteservice"

    def __init__(self, api_key: str, base_url: str, timeout: float, user_agent: str):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.user_agent = user_agent

    def get_route(
        self,
        start_lat: float,
        start_lon: float,
        end_lat: float,
        end_lon: float,
    ) -> RouteResult:
        url = f"{self.base_url}/v2/directions/driving-car/geojson"
        headers = {
            "Authorization": self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json, application/geo+json",
            "User-Agent": self.user_agent,
        }
        body = {
            "coordinates": [[start_lon, start_lat], [end_lon, end_lat]],
            "instructions": False,
        }

        try:
            resp = requests.post(url, json=body, headers=headers, timeout=(3.0, self.timeout))
        except requests.Timeout as exc:
            raise RoutingProviderUnavailableError(
                "OpenRouteService timed out while fetching driving route."
            ) from exc
        except requests.RequestException as exc:
            raise RoutingProviderError(
                f"Network error contacting OpenRouteService: {exc}"
            ) from exc

        if resp.status_code in (408, 410, 429):
            raise RoutingProviderUnavailableError(
                f"OpenRouteService unavailable (HTTP {resp.status_code})."
            )
        if resp.status_code in (401, 403):
            raise RoutingProviderUnavailableError(
                "OpenRouteService rejected API credentials."
            )
        if resp.status_code in (400, 404):
            raise RouteNotFoundError(
                "No drivable route found between the specified coordinates."
            )
        if resp.status_code >= 400:
            raise RoutingProviderUnavailableError(
                f"OpenRouteService upstream error (HTTP {resp.status_code})."
            )

        try:
            data = resp.json()
            feature = data["features"][0]
            coords = feature["geometry"]["coordinates"]
            summary = feature["properties"]["summary"]
            distance_m = float(summary["distance"])
            duration_s = float(summary["duration"])
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise RoutingProviderError(
                "OpenRouteService returned a malformed GeoJSON response."
            ) from exc

        if not coords or len(coords) < 2:
            raise RoutingProviderError("OpenRouteService returned an empty route geometry.")

        return RouteResult(
            distance_miles=distance_m / METERS_PER_MILE,
            duration_hours=duration_s / 3600.0,
            coordinates_lon_lat=[[float(pt[0]), float(pt[1])] for pt in coords],
            provider=self.name,
            cached=False,
            external_calls=1,
        )


class OSRMProvider(BaseRouteProvider):
    """FOSSGIS public OSRM server fallback (no API key required)."""

    name = "osrm"

    def __init__(self, base_url: str, timeout: float, user_agent: str):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.user_agent = user_agent

    def get_route(
        self,
        start_lat: float,
        start_lon: float,
        end_lat: float,
        end_lon: float,
    ) -> RouteResult:
        url = (
            f"{self.base_url}/route/v1/driving/"
            f"{start_lon:.6f},{start_lat:.6f};{end_lon:.6f},{end_lat:.6f}"
        )
        params = {
            "overview": "full",
            "geometries": "geojson",
            "steps": "false",
        }
        headers = {"User-Agent": self.user_agent}

        try:
            resp = requests.get(url, params=params, headers=headers, timeout=(3.0, self.timeout))
        except requests.Timeout as exc:
            raise RoutingProviderUnavailableError(
                "OSRM routing provider timed out while fetching driving route."
            ) from exc
        except requests.RequestException as exc:
            raise RoutingProviderError(
                f"Network error contacting OSRM routing provider: {exc}"
            ) from exc

        if resp.status_code == 429:
            raise RoutingProviderUnavailableError("OSRM routing rate limit exceeded (HTTP 429).")
        if resp.status_code >= 500:
            raise RoutingProviderUnavailableError(
                f"OSRM routing upstream error (HTTP {resp.status_code})."
            )
        if 400 <= resp.status_code < 500:
            raise RouteNotFoundError(
                "No drivable route found between the specified coordinates."
            )

        try:
            data = resp.json()
            code = data.get("code")
            if code in ("NoRoute", "NoSegment"):
                raise RouteNotFoundError(
                    "No drivable route found between the specified coordinates."
                )
            if code != "Ok":
                raise RoutingProviderError(f"Unexpected OSRM status code: {code}")
            route = data["routes"][0]
            coords = route["geometry"]["coordinates"]
            distance_m = float(route["distance"])
            duration_s = float(route["duration"])
        except RouteNotFoundError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise RoutingProviderError(
                "OSRM routing provider returned a malformed GeoJSON response."
            ) from exc

        if not coords or len(coords) < 2:
            raise RoutingProviderError("OSRM returned an empty route geometry.")

        return RouteResult(
            distance_miles=distance_m / METERS_PER_MILE,
            duration_hours=duration_s / 3600.0,
            coordinates_lon_lat=[[float(pt[0]), float(pt[1])] for pt in coords],
            provider=self.name,
            cached=False,
            external_calls=1,
        )


def _route_cache_key(start_lat: float, start_lon: float, end_lat: float, end_lon: float) -> str:
    """Provider-agnostic rounded coordinate cache key (~11 m precision at 4 decimal places)."""
    return f"route:{start_lat:.4f},{start_lon:.4f}:{end_lat:.4f},{end_lon:.4f}"


def _prune_route_cache(max_entries: int) -> None:
    now = timezone.now()
    RouteCache.objects.filter(expires_at__lte=now).delete()
    total = RouteCache.objects.count()
    if total > max_entries:
        overflow_ids = list(
            RouteCache.objects.order_by("created_at").values_list("id", flat=True)[
                : total - max_entries
            ]
        )
        RouteCache.objects.filter(id__in=overflow_ids).delete()


def _activate_ors_cooldown(seconds: int) -> None:
    if seconds > 0:
        cache.set(ORS_COOLDOWN_CACHE_KEY, True, timeout=seconds)


def get_cached_or_fetch_route(
    start: ResolvedLocation,
    finish: ResolvedLocation,
) -> RouteResult:
    """Return a driving route from SQLite cache or fetch via ORS (with OSRM fallback)."""
    # Same start and finish -> zero-mile route with 0 external calls.
    if abs(start.lat - finish.lat) < 1e-4 and abs(start.lon - finish.lon) < 1e-4:
        return RouteResult(
            distance_miles=0.0,
            duration_hours=0.0,
            coordinates_lon_lat=[[start.lon, start.lat], [finish.lon, finish.lat]],
            provider="local",
            cached=False,
            external_calls=0,
        )

    cfg = settings.FUEL_ROUTE_CONFIG
    cache_key = _route_cache_key(start.lat, start.lon, finish.lat, finish.lon)
    now = timezone.now()

    cached_entry = RouteCache.objects.filter(cache_key=cache_key, expires_at__gt=now).first()
    if cached_entry is not None:
        return RouteResult(
            distance_miles=cached_entry.distance_miles,
            duration_hours=cached_entry.duration_hours,
            coordinates_lon_lat=json.loads(cached_entry.coordinates_json),
            provider=cached_entry.provider,
            cached=True,
            external_calls=0,
        )

    provider_pref = cfg.get("ROUTING_PROVIDER", "ors")
    allow_osrm_fallback = bool(cfg.get("ROUTING_FALLBACK_OSRM", True))
    ors_key = cfg.get("ORS_API_KEY", "")
    timeout = float(cfg.get("HTTP_TIMEOUT_SECONDS", 8.0))
    user_agent = cfg.get("HTTP_USER_AGENT", "spotter-fuel-route-api/1.0")
    cooldown_seconds = int(cfg.get("ORS_COOLDOWN_SECONDS", 60))

    osrm = OSRMProvider(
        base_url=cfg["OSRM_BASE_URL"],
        timeout=timeout,
        user_agent=user_agent,
    )
    ors = OpenRouteServiceProvider(
        api_key=ors_key,
        base_url=cfg["ORS_BASE_URL"],
        timeout=timeout,
        user_agent=user_agent,
    )

    calls_made = 0
    result: RouteResult | None = None

    use_ors_first = (
        provider_pref == "ors"
        and bool(ors_key)
        and not cache.get(ORS_COOLDOWN_CACHE_KEY)
    )

    if use_ors_first:
        calls_made += 1
        try:
            result = ors.get_route(start.lat, start.lon, finish.lat, finish.lon)
        except RouteNotFoundError:
            raise
        except (RoutingProviderError, RoutingProviderUnavailableError) as exc:
            logger.warning("OpenRouteService failed (%s); activating cooldown.", exc.message)
            _activate_ors_cooldown(cooldown_seconds)
            if not allow_osrm_fallback:
                raise
            calls_made += 1
            result = osrm.get_route(start.lat, start.lon, finish.lat, finish.lon)
    elif provider_pref == "osrm" or allow_osrm_fallback:
        calls_made += 1
        result = osrm.get_route(start.lat, start.lon, finish.lat, finish.lon)
    else:
        raise RoutingProviderUnavailableError(
            "OpenRouteService API key is not configured and OSRM fallback is disabled."
        )

    final_result = RouteResult(
        distance_miles=result.distance_miles,
        duration_hours=result.duration_hours,
        coordinates_lon_lat=result.coordinates_lon_lat,
        provider=result.provider,
        cached=False,
        external_calls=calls_made,
    )

    ttl = int(cfg.get("ROUTE_CACHE_TTL_SECONDS", 86400))
    RouteCache.objects.update_or_create(
        cache_key=cache_key,
        defaults={
            "provider": final_result.provider,
            "distance_miles": final_result.distance_miles,
            "duration_hours": final_result.duration_hours,
            "coordinates_json": json.dumps(final_result.coordinates_lon_lat),
            "expires_at": now + timedelta(seconds=ttl),
        },
    )
    _prune_route_cache(int(cfg.get("ROUTE_CACHE_MAX_ENTRIES", 1000)))
    return final_result
