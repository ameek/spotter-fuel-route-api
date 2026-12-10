"""Shared route-planning orchestration pipeline used by both JSON API and Leaflet map views."""

from __future__ import annotations

import logging
import time

from django.conf import settings

from fuelroute.services.corridor import find_corridor_stations
from fuelroute.services.fuel_planner import plan_fuel_stops
from fuelroute.services.locations import resolve_location
from fuelroute.services.routing import get_cached_or_fetch_route

logger = logging.getLogger("fuelroute.planner")


def _build_assumptions(
    *,
    max_range_miles: float,
    mpg: float,
    corridor_miles: float,
    start_fuel_mode: str,
    start_empty_radius_miles: float,
    price_strategy: str,
    distance_miles: float,
    stop_count: int,
) -> list[str]:
    assumptions: list[str] = []
    if start_fuel_mode == "full":
        assumptions.append(
            f"Vehicle starts with a full tank ({max_range_miles:g} miles / "
            f"{max_range_miles / mpg:g} gallons at {mpg:g} MPG) that is not charged."
        )
        if stop_count == 0 and distance_miles <= max_range_miles:
            assumptions.append(
                f"Trip distance ({distance_miles:.1f} mi) is within the {max_range_miles:g}-mile "
                "starting tank range, so no paid fuel stops are required ($0.00 fuel spend)."
            )
    else:
        assumptions.append(
            f"Vehicle starts with an empty tank and takes its initial fill at the cheapest "
            f"station within {start_empty_radius_miles:g} miles of the start."
        )

    assumptions.extend(
        [
            "No minimum fuel reserve is required at the finish; unused fuel is not refunded.",
            "Partial fills are allowed to minimize total USD spent on fuel.",
            (
                f"Stations within {corridor_miles:g} miles straight-line distance of the route "
                "polyline are considered 'along the route'; off-highway detour miles are not added."
            ),
            f"Duplicate OPIS station price rows are aggregated using strategy='{price_strategy}'.",
            "Canadian stations are excluded; scope covers the 48 contiguous US states and Washington, DC.",
        ]
    )
    return assumptions


def build_route_plan(start_input: str, finish_input: str) -> dict:
    """Execute the full resolve -> route -> corridor -> fuel-plan pipeline."""
    cfg = settings.FUEL_ROUTE_CONFIG
    max_range_miles = float(cfg["VEHICLE_RANGE_MILES"])
    mpg = float(cfg["VEHICLE_MPG"])
    corridor_miles = float(cfg["CORRIDOR_MILES"])
    start_fuel_mode = str(cfg["START_FUEL_MODE"]).lower()
    start_empty_radius_miles = float(cfg["START_EMPTY_RADIUS_MILES"])
    price_strategy = str(cfg["PRICE_STRATEGY"]).lower()

    t_total_start = time.perf_counter()

    # 1. Resolve start and finish locations (local US Place table / lat,lon first).
    t0 = time.perf_counter()
    start_loc = resolve_location(start_input, field_name="start")
    finish_loc = resolve_location(finish_input, field_name="finish")
    resolve_ms = (time.perf_counter() - t0) * 1000.0

    # 2. Fetch or load cached driving route (at most 1 routing call uncached, 0 cached).
    t1 = time.perf_counter()
    route = get_cached_or_fetch_route(start_loc, finish_loc)
    route_ms = (time.perf_counter() - t1) * 1000.0

    # 3. Filter geocoded US stations within CORRIDOR_MILES of route polyline.
    t2 = time.perf_counter()
    need_corridor = (
        route.distance_miles > 0.0
        and not (start_fuel_mode == "full" and route.distance_miles <= max_range_miles)
    )
    candidates = (
        find_corridor_stations(
            route.coordinates_lon_lat,
            route.distance_miles,
            corridor_miles=corridor_miles,
        )
        if need_corridor
        else []
    )
    corridor_ms = (time.perf_counter() - t2) * 1000.0

    # 4. Run cost-optimal fuel stop planner.
    t3 = time.perf_counter()
    plan = plan_fuel_stops(
        route.distance_miles,
        candidates,
        max_range_miles=max_range_miles,
        mpg=mpg,
        start_fuel_mode=start_fuel_mode,
        start_empty_radius_miles=start_empty_radius_miles,
        corridor_miles=corridor_miles,
    )
    plan_ms = (time.perf_counter() - t3) * 1000.0

    total_ms = round((time.perf_counter() - t_total_start) * 1000.0, 2)
    total_external_calls = (
        start_loc.external_calls + finish_loc.external_calls + route.external_calls
    )

    logger.info(
        "route_plan start=%r finish=%r dist=%.1fmi provider=%s cached=%s calls=%d "
        "stops=%d cost=$%s timings_ms(resolve=%.1f route=%.1f corridor=%.1f plan=%.1f total=%.1f)",
        start_loc.resolved_label,
        finish_loc.resolved_label,
        route.distance_miles,
        route.provider,
        route.cached,
        total_external_calls,
        len(plan.stops),
        plan.total_fuel_cost_usd,
        resolve_ms,
        route_ms,
        corridor_ms,
        plan_ms,
        total_ms,
    )

    assumptions = _build_assumptions(
        max_range_miles=max_range_miles,
        mpg=mpg,
        corridor_miles=corridor_miles,
        start_fuel_mode=start_fuel_mode,
        start_empty_radius_miles=start_empty_radius_miles,
        price_strategy=price_strategy,
        distance_miles=route.distance_miles,
        stop_count=len(plan.stops),
    )

    return {
        "start": {
            "input": start_loc.input_text,
            "resolved": start_loc.resolved_label,
            "lat": round(start_loc.lat, 6),
            "lon": round(start_loc.lon, 6),
            "source": start_loc.source,
        },
        "finish": {
            "input": finish_loc.input_text,
            "resolved": finish_loc.resolved_label,
            "lat": round(finish_loc.lat, 6),
            "lon": round(finish_loc.lon, 6),
            "source": finish_loc.source,
        },
        "route": {
            "distance_miles": round(route.distance_miles, 2),
            "duration_hours": round(route.duration_hours, 2),
            "geometry": {
                "type": "LineString",
                "coordinates": route.coordinates_lon_lat,
            },
        },
        "vehicle": {
            "max_range_miles": max_range_miles,
            "mpg": mpg,
            "start_fuel": start_fuel_mode,
        },
        "fuel_stops": [
            {
                "stop_number": stop.stop_number,
                "opis_id": stop.opis_id,
                "name": stop.name,
                "address": stop.address,
                "city": stop.city,
                "state": stop.state,
                "lat": round(stop.lat, 6),
                "lon": round(stop.lon, 6),
                "mile_marker": stop.mile_marker,
                "distance_from_route_miles": stop.distance_from_route_miles,
                "price_per_gallon_usd": float(stop.price_per_gallon_usd),
                "gallons_purchased": float(stop.gallons_purchased),
                "cost_usd": float(stop.cost_usd),
            }
            for stop in plan.stops
        ],
        "summary": {
            "number_of_stops": len(plan.stops),
            "total_gallons_purchased": float(plan.total_gallons_purchased),
            "fuel_consumed_gallons": float(plan.fuel_consumed_gallons),
            "total_fuel_cost_usd": float(plan.total_fuel_cost_usd),
        },
        "meta": {
            "routing_provider": route.provider,
            "external_api_calls": total_external_calls,
            "cached": route.cached,
            "processing_ms": total_ms,
            "assumptions": assumptions,
        },
    }
