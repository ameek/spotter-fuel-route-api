"""Pure-Python cost-optimal fuel stop planner (zero Django dependencies)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Sequence

from fuelroute.services.exceptions import InfeasibleRouteError

CENT = Decimal("0.01")
GALLON_QUANT = Decimal("0.001")
EPS = 1e-6


@dataclass(frozen=True)
class FuelCandidate:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    lat: float
    lon: float
    mile_marker: float
    distance_from_route_miles: float
    price_per_gallon: Decimal


@dataclass(frozen=True)
class PlannedStop:
    stop_number: int
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    lat: float
    lon: float
    mile_marker: float
    distance_from_route_miles: float
    price_per_gallon_usd: Decimal
    gallons_purchased: Decimal
    cost_usd: Decimal


@dataclass(frozen=True)
class FuelPlanResult:
    stops: list[PlannedStop]
    total_gallons_purchased: Decimal
    fuel_consumed_gallons: Decimal
    total_fuel_cost_usd: Decimal


def _deduplicate_by_mile(
    candidates: Sequence[FuelCandidate],
    total_miles: float,
) -> list[FuelCandidate]:
    """Filter candidates to [0, total_miles] and keep only the cheapest station at identical mile markers."""
    valid = [
        c for c in candidates if -EPS <= c.mile_marker <= total_miles + EPS
    ]
    valid.sort(
        key=lambda c: (
            max(0.0, min(total_miles, c.mile_marker)),
            c.price_per_gallon,
            c.distance_from_route_miles,
            c.opis_id,
        )
    )

    deduped: list[FuelCandidate] = []
    for cand in valid:
        clamped_mile = max(0.0, min(total_miles, cand.mile_marker))
        if deduped and abs(clamped_mile - deduped[-1].mile_marker) <= EPS:
            # Already sorted by price ascending, so the earlier entry is cheaper or equal.
            continue
        if clamped_mile != cand.mile_marker:
            cand = FuelCandidate(
                opis_id=cand.opis_id,
                name=cand.name,
                address=cand.address,
                city=cand.city,
                state=cand.state,
                lat=cand.lat,
                lon=cand.lon,
                mile_marker=clamped_mile,
                distance_from_route_miles=cand.distance_from_route_miles,
                price_per_gallon=cand.price_per_gallon,
            )
        deduped.append(cand)
    return deduped


def plan_fuel_stops(
    total_miles: float,
    candidates: Sequence[FuelCandidate],
    *,
    max_range_miles: float = 500.0,
    mpg: float = 10.0,
    start_fuel_mode: str = "full",
    start_empty_radius_miles: float = 10.0,
    corridor_miles: float | None = None,
) -> FuelPlanResult:
    """Compute the minimum-cost refuelling sequence along a fixed route.

    Greedy lookahead invariant (exact for continuous partial-fill refuelling):
    - At each node (real station or virtual full-tank start at mile 0 with price 0),
      inspect all reachable nodes strictly ahead within max_range_miles (including
      virtual finish at total_miles with price 0).
    - If there is a reachable node with price <= current price, pick the earliest
      such node and purchase only enough fuel to reach it (0 if current fuel suffices).
    - Otherwise, fill the tank completely to max_range_miles at the current station
      (0 purchased at virtual start since it starts full) and advance to the cheapest
      reachable station ahead (tie-breaking by earliest mile marker).
    """
    if max_range_miles <= 0 or mpg <= 0:
        raise ValueError("max_range_miles and mpg must be positive.")

    mode = start_fuel_mode.strip().lower()
    if mode not in {"full", "empty"}:
        raise ValueError(f"Unsupported start_fuel_mode '{start_fuel_mode}'. Expected 'full' or 'empty'.")

    consumed_gallons = (Decimal(str(max(0.0, total_miles))) / Decimal(str(mpg))).quantize(
        GALLON_QUANT, rounding=ROUND_HALF_UP
    )

    if total_miles <= EPS:
        return FuelPlanResult(
            stops=[],
            total_gallons_purchased=Decimal("0.000"),
            fuel_consumed_gallons=Decimal("0.000"),
            total_fuel_cost_usd=Decimal("0.00"),
        )

    if mode == "full" and total_miles <= max_range_miles + EPS:
        return FuelPlanResult(
            stops=[],
            total_gallons_purchased=Decimal("0.000"),
            fuel_consumed_gallons=consumed_gallons,
            total_fuel_cost_usd=Decimal("0.00"),
        )

    stations = _deduplicate_by_mile(candidates, total_miles)

    # Build uniform node sequence:
    # Each node is (mile_marker, price_per_gallon, FuelCandidate | None).
    # Virtual start (in full mode) has mile=0, price=0, cand=None.
    # Virtual finish has mile=total_miles, price=0, cand=None.
    nodes: list[tuple[float, Decimal, FuelCandidate | None]] = []
    purchases_miles: dict[int, float] = {}

    if mode == "full":
        nodes.append((0.0, Decimal("0"), None))
        for st in stations:
            if st.mile_marker > EPS and st.mile_marker < total_miles - EPS:
                nodes.append((st.mile_marker, st.price_per_gallon, st))
            elif st.mile_marker <= EPS and total_miles > max_range_miles + EPS:
                # A station right at mile 0 cannot beat a free full tank (price 0).
                continue
        nodes.append((total_miles, Decimal("0"), None))
        curr_idx = 0
        curr_fuel = max_range_miles
    else:
        # Empty mode: pick the cheapest station within [0, start_empty_radius_miles].
        initial_pool = [
            st for st in stations if st.mile_marker <= start_empty_radius_miles + EPS
        ]
        if not initial_pool:
            first_mile = stations[0].mile_marker if stations else total_miles
            raise InfeasibleRouteError(
                f"No fuel station found within {start_empty_radius_miles:.1f} miles of start "
                f"for empty-tank mode (nearest station at mile {first_mile:.1f}).",
                gap_start_mile=0.0,
                gap_end_mile=first_mile,
                corridor_miles=corridor_miles,
            )
        start_station = min(
            initial_pool, key=lambda st: (st.price_per_gallon, st.mile_marker)
        )
        nodes.append((start_station.mile_marker, start_station.price_per_gallon, start_station))
        for st in stations:
            if st.mile_marker > start_station.mile_marker + EPS and st.mile_marker < total_miles - EPS:
                nodes.append((st.mile_marker, st.price_per_gallon, st))
        nodes.append((total_miles, Decimal("0"), None))
        curr_idx = 0
        curr_fuel = 0.0
        # Account for the positioning distance from mile 0 to start_station at start_station's price.
        if start_station.mile_marker > EPS:
            purchases_miles[0] = start_station.mile_marker

    finish_idx = len(nodes) - 1

    while curr_idx < finish_idx:
        curr_mile, curr_price, curr_cand = nodes[curr_idx]

        # Gather all nodes strictly ahead within a full tank (max_range_miles).
        reachable: list[int] = []
        for nxt in range(curr_idx + 1, finish_idx + 1):
            if nodes[nxt][0] - curr_mile <= max_range_miles + EPS:
                reachable.append(nxt)
            else:
                break

        if not reachable:
            next_mile = nodes[curr_idx + 1][0]
            corridor_hint = (
                f" within {corridor_miles:g} miles of the route" if corridor_miles else ""
            )
            raise InfeasibleRouteError(
                f"No fuel station{corridor_hint} between mile {curr_mile:.1f} and "
                f"mile {next_mile:.1f} (gap {next_mile - curr_mile:.1f} mi exceeds "
                f"{max_range_miles:g}-mile range).",
                gap_start_mile=curr_mile,
                gap_end_mile=next_mile,
                corridor_miles=corridor_miles,
            )

        # Case A1: earliest reachable node with strictly cheaper price (finish has price 0).
        strictly_cheaper_idx: int | None = None
        for nxt in reachable:
            if nodes[nxt][1] < curr_price:
                strictly_cheaper_idx = nxt
                break

        # Case A2: if no strictly cheaper node is within range, jump to the farthest
        # equal-price station within range (same optimal cost, fewer redundant stops).
        target_idx = strictly_cheaper_idx
        if target_idx is None:
            for nxt in reversed(reachable):
                if nodes[nxt][1] == curr_price:
                    target_idx = nxt
                    break

        if target_idx is not None:
            dist_needed = nodes[target_idx][0] - curr_mile
            buy_miles = max(0.0, dist_needed - curr_fuel)
            if buy_miles > EPS and curr_cand is not None:
                purchases_miles[curr_idx] = purchases_miles.get(curr_idx, 0.0) + buy_miles
            curr_fuel = max(0.0, curr_fuel + buy_miles - dist_needed)
            curr_idx = target_idx
        else:
            # Case B: current node is strictly cheaper than every reachable station (and finish
            # is out of range). Fill tank to capacity (0 bought at virtual start, already full)
            # and drive to the cheapest reachable station ahead (earliest mile on price ties).
            buy_miles = max(0.0, max_range_miles - curr_fuel)
            if buy_miles > EPS and curr_cand is not None:
                purchases_miles[curr_idx] = purchases_miles.get(curr_idx, 0.0) + buy_miles
            curr_fuel = max_range_miles

            cheapest_next_idx = min(
                reachable,
                key=lambda idx: (nodes[idx][1], nodes[idx][0]),
            )
            dist_to_next = nodes[cheapest_next_idx][0] - curr_mile
            curr_fuel = max(0.0, curr_fuel - dist_to_next)
            curr_idx = cheapest_next_idx

    # Materialize itemized PlannedStop list using Decimal arithmetic.
    stops: list[PlannedStop] = []
    total_gallons = Decimal("0.000")
    total_cost = Decimal("0.00")
    mpg_dec = Decimal(str(mpg))

    for idx in sorted(purchases_miles):
        buy_miles = purchases_miles[idx]
        if buy_miles <= EPS:
            continue
        cand = nodes[idx][2]
        if cand is None:
            continue

        gallons = (Decimal(str(buy_miles)) / mpg_dec).quantize(
            GALLON_QUANT, rounding=ROUND_HALF_UP
        )
        cost = (gallons * cand.price_per_gallon).quantize(CENT, rounding=ROUND_HALF_UP)

        stops.append(
            PlannedStop(
                stop_number=len(stops) + 1,
                opis_id=cand.opis_id,
                name=cand.name,
                address=cand.address,
                city=cand.city,
                state=cand.state,
                lat=cand.lat,
                lon=cand.lon,
                mile_marker=round(cand.mile_marker, 2),
                distance_from_route_miles=round(cand.distance_from_route_miles, 2),
                price_per_gallon_usd=cand.price_per_gallon,
                gallons_purchased=gallons,
                cost_usd=cost,
            )
        )
        total_gallons += gallons
        total_cost += cost

    return FuelPlanResult(
        stops=stops,
        total_gallons_purchased=total_gallons.quantize(GALLON_QUANT, rounding=ROUND_HALF_UP),
        fuel_consumed_gallons=consumed_gallons,
        total_fuel_cost_usd=total_cost.quantize(CENT, rounding=ROUND_HALF_UP),
    )
