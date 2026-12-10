# Spotter Fuel-Optimized Route API — Design & Implementation Plan

* **Author:** Yeazullah Aziz
* **Status:** Approved (EGM Review Findings Resolved)
* **Date:** 2026-12-10
* **Target Runtime:** Python 3.12–3.14, Django 6.1.x, Django REST Framework 3.18.x, SQLite

---

## Overview

This document specifies the architecture for a Django REST API that accepts a US `start` and `finish` location, retrieves a driving route using at most one external routing API call per uncached route (zero on cached repeats), and computes cost-optimal fuel stops along the route. Fuel stops respect a 500-mile maximum vehicle range and 10 MPG fuel economy using the supplied OPIS (Oil Price Information Service) retail truckstop price CSV (`data/fuel-prices-for-be-assessment.csv`). The API returns route GeoJSON, itemized fuel stops, total USD fuel cost, and a URL to an interactive Leaflet HTML map.

## The Problem

Standard routing APIs compute shortest or fastest driving paths, not minimum-cost refuelling sequences along a route. Building a fast, cost-optimal fuel planner on top of the supplied CSV presents two primary engineering challenges:

1. **Raw dataset structure (`data/fuel-prices-for-be-assessment.csv`, 8,151 data rows, CRLF UTF-8):** Columns are `OPIS Truckstop ID`, `Truckstop Name`, `Address`, `City`, `State`, `Rack ID` (wholesale pricing region code), and `Retail Price`. The file contains **no latitude/longitude coordinates**, **trailing spaces** in `City` (1,256 rows), `Address` (97 rows), and `Truckstop Name` (3 rows), **620 Canadian rows** (9 provinces), **1 mojibake name** (`Stuckeyâ€™s Travel Center West`, ID `71108`), and **678 duplicated OPIS IDs** carrying multiple price rows (568 in the US).
2. **Operational constraints:** Latest stable Django (6.1.x), low latency (target `< 1,000 ms` p95 uncached, `< 100 ms` cached), minimal external routing API calls (1 on uncached happy path, 0 on cache hit, 2–3 maximum when fallback routing or external geocoding triggers), and strict 500-mile tank range at 10 MPG.

## Goals

* **G1 (Route + Map Output):** Expose `POST /api/v1/route-plan/` (and convenience `GET`), `GET /api/v1/route-plan/map/` (Leaflet HTML), and `GET /api/v1/health/`.
* **G2 (Cost-Optimal 500-Mile Planning):** Compute a valid refuelling plan where no consecutive leg (`start -> stop_1 -> ... -> stop_k -> finish`) exceeds 500 miles and total USD spent on fuel matches an exact dynamic-programming / brute-force baseline verified in automated tests.
* **G3 (Offline Data Cleaning & Geocoding):** Idempotently ingest `data/fuel-prices-for-be-assessment.csv` via Django management commands, excluding Canadian rows, cleaning whitespace/mojibake, collapsing duplicate OPIS IDs deterministically, and attaching offline city-centroid coordinates from the US Census Gazetteer Places dataset (`>= 85%` station match rate target).
* **G4 (External Call Budget, Latency & Quota Protection):** Achieve `1` external routing call on uncached `"City, ST"` / `"lat,lon"` requests and `0` on cached repeats (and `<= 3` if optional external geocoding or routing fallback occurs), target `< 1,000 ms` p95 uncached and `< 100 ms` cached, and enforce DRF rate throttling plus a short ORS failure cooldown.
* **G5 (Auditability & Documentation):** Maintain step-by-step `DEVELOPMENT_LOG.md`, deterministic HTTP error contracts (`400`, `422`, `502`, `503`), unit + mocked API tests, a Postman collection, and a `README.md` supporting local setup in under 5 minutes.

## Non-Goals

* **NG1:** Multi-waypoint routing, round trips, or commercial truck-height/hazmat routing restrictions.
* **NG2:** Real-time fuel price scraping or live station price APIs (only the supplied CSV is used).
* **NG3:** Computing road-network detours to off-highway stations (stations within `CORRIDOR_MILES` straight-line distance are treated as on-route with 0 detour miles added).
* **NG4:** Supporting non-US routes or non-contiguous US states/territories absent from the price dataset (Alaska, Hawaii, Puerto Rico, and territories). The supported geographic scope is the **48 contiguous US states plus Washington, DC** (DC routes seamlessly use adjacent MD/VA stations within the corridor).
* **NG5:** Production cloud deployment (Kubernetes, PostGIS, Redis cluster).

## Assumptions & Configurable Defaults

All operational defaults below are configurable via environment variables and surfaced in every response's `meta.assumptions`:

1. **Starting Fuel (`START_FUEL_MODE=full`):** Default `"full"` assumes the vehicle starts with a full 500-mile (50-gallon) unbilled tank. Trips `<= 500` miles require 0 stops and cost `$0.00`. Optional `"empty"` mode requires an initial fill at the cheapest station within `START_EMPTY_RADIUS_MILES` (default `10.0`).
2. **Ending Fuel:** No reserve is required at `finish`, and unused fuel is not refunded.
3. **Corridor Width (`CORRIDOR_MILES=5`):** Fixed per configuration; stations within 5.0 miles straight-line distance of the route polyline are eligible. Each stop reports `distance_from_route_miles`, and detour miles are not added to trip distance. If no feasible chain exists within `CORRIDOR_MILES`, the API returns HTTP `422`.
4. **Partial Fills:** Allowed. At each stop, the vehicle buys either the exact fuel needed to reach the next cheaper/equal station (or finish) within 500 miles, or fills to 500 miles when no cheaper/equal station exists within range.
5. **Duplicate Station Prices (`PRICE_STRATEGY=min`):** Among multiple rows sharing an `OPIS Truckstop ID`, default `"min"` selects the lowest listed price (`"median"` and `"mean"` are configurable). Non-price fields (`Truckstop Name`, `Address`) are selected deterministically by taking the longest cleaned string (ties broken alphabetically). `price_min`, `price_median`, `price_max`, and `price_row_count` are all stored on `Station`.
6. **Canadian Stations:** Excluded by default (620 rows across AB, BC, MB, NB, NS, ON, QC, SK, YT) because routes must stay within the contiguous US and Canadian retail prices follow a separate distribution (median ~4.45 vs 3.40 US).
7. **Unmatched Station Coordinates:** Stations whose `(city, state)` cannot be matched in the offline Census Places table retain `latitude=None, longitude=None` and are excluded from route corridor matching rather than triggering runtime geocoding calls.
8. **Rounding Policy:** Fuel purchase gallons are computed in `Decimal` (`miles / 10`), each stop's `cost_usd` is rounded to 2 decimal places (`ROUND_HALF_UP`), and `summary.total_fuel_cost_usd` equals the sum of itemized `cost_usd` values so line items always reconcile exactly.

## Critical User Journeys (CUJs)

### CUJ 1: Short Trip (<= 500 Miles)

* **Given:** `Place` and geocoded US `Station` records are loaded, and `START_FUEL_MODE=full`.
* **When:** A client sends `POST /api/v1/route-plan/` with `{"start": "Dallas, TX", "finish": "Houston, TX"}` (~240 miles).
* **Then:** Both endpoints resolve locally (`source="local_places"`), one routing call runs (`external_api_calls=1`, `0` on repeat), `fuel_stops` is `[]`, `summary.total_fuel_cost_usd` is `0.0`, `summary.fuel_consumed_gallons` is `~24.0`, and `map_url` serves HTTP 200 Leaflet HTML.

### CUJ 2: Cross-Country Trip (> 500 Miles)

* **When:** A client sends `POST /api/v1/route-plan/` with `{"start": "New York, NY", "finish": "Los Angeles, CA"}`.
* **Then:** One routing request returns the GeoJSON `LineString` (~2,790 miles), corridor filtering extracts stations within 5 miles with normalized cumulative mile markers, the fuel planner selects cost-optimal stops with every gap `<= 500` miles, and `map_url` displays the route polyline, start/finish pins, and numbered fuel stops with popups.

### CUJ 3: Validation, Infeasibility & Provider Errors

* Missing/invalid fields -> `400` (`invalid_input`).
* Unresolvable location -> `400` (`location_not_found`).
* Outside contiguous US + DC (e.g., `"Toronto, ON"` or coordinates in Canada/Mexico/overseas) -> `400` (`outside_usa`).
* No feasible refuelling chain within `CORRIDOR_MILES` -> `422` (`no_feasible_fuel_plan`) with the uncovered `[gap_start_mile, gap_end_mile]` interval.
* Upstream unroutable coordinates (`4xx` from routing provider) -> `422` (`route_not_found`).
* Upstream routing timeout/5xx/malformed payload -> `502` (`routing_provider_error`); rate-limited (`429`) or provider unavailable after fallback -> `503` (`routing_provider_unavailable`).

### CUJ 4: Offline Data Ingestion

* Running `python manage.py load_us_places` followed by `python manage.py load_fuel_prices data/fuel-prices-for-be-assessment.csv` idempotently populates `Place` (48 contiguous US states + DC) and `Station` (6,626 unique US stations, 620 Canadian rows skipped) and prints exact counts and geocoded match rate.

## Technical Plan (Architecture)

```text
Client (Postman / Browser)
   │
   ├─ POST/GET /api/v1/route-plan/ ──► RoutePlanView (DRF AnonRateThrottle + Serializer)
   │                                         │
   ├─ GET /api/v1/route-plan/map/  ──► RouteMapView (DRF AnonRateThrottle + Template)
   │                                         │
   │                                         ▼ (shared service: plan_route(start, finish))
   │                                   LocationResolver
   │                                    1. "lat,lon" parser
   │                                    2. Local Place table ("City, ST")
   │                                    3. Optional cached external geocoder (GeocodeCache)
   │                                    4. Contiguous-US + DC polygon validation
   │                                         │
   │                                         ▼
   │                                   RouteService (SQLite RouteCache -> Provider)
   │                                    1. Check RouteCache by rounded coords (4 dp)
   │                                    2. Primary: OpenRouteService Directions V2 (with cooldown)
   │                                    3. Fallback: FOSSGIS OSRM (when enabled / ORS unavailable)
   │                                         │
   │                                         ▼
   │                                   CorridorFilter (in-memory StationIndex)
   │                                    1. Normalized cumulative haversine mile markers
   │                                    2. Segment-walked 1° floor-grid cells (+ cos(lat) margin)
   │                                    3. Local planar point-to-segment distance <= CORRIDOR_MILES
   │                                         │
   │                                         ▼
   │                                   FuelPlanner (pure Python, exact greedy solver)
   │                                         │
   │                                         ▼
   │                                   JSON Response / Leaflet HTML
   │
   └─ GET /api/v1/health/ ───────────► HealthView (DB counts + active routing provider)
```

### Key Architectural Decisions

1. **Shared Orchestration & Persistent SQLite Caching (`RouteCache`, `GeocodeCache`):** Both `RoutePlanView` and `RouteMapView` delegate to a single `plan_route(start, finish)` service and share DRF `AnonRateThrottle` protection. Storing cached route payloads and external geocode lookups in SQLite tables (`RouteCache`, `GeocodeCache`, keyed by 4-decimal-place rounded coordinates `~11 m` with TTL expiration and a bounded row cap of `1,000`) ensures cache hits survive dev-server reloads, work across multiple WSGI workers, and prevent `RouteMapView` from triggering duplicate routing calls even after a fallback to OSRM.
2. **Contiguous-US + DC Polygon Validation:** Rather than a single rectangular bounding box (which falsely accepts southern Canadian cities like Toronto `43.65, -79.38` and northern Mexican cities), `is_in_contiguous_usa(lat, lon)` uses a compact ray-casting polygon tracing the contiguous 48 US states + DC border, complemented by explicit rejection of Canadian province codes during `"City, ST"` parsing.
3. **Segment-Indexed In-Memory Corridor Filtering:** All geocoded US `Station` records (~6,000–6,626 rows) are loaded lazily into immutable `StationRecord` frozen dataclasses bucketed into a `1° × 1°` grid using `math.floor(lat)` and `math.floor(lon)` (reloaded automatically if the DB station count changes, or manually via `clear_station_index()`). For each route, polyline segments are mapped onto their intersecting grid cells expanded by `lat_margin = corridor_miles / 69.172` and `lon_margin = corridor_miles / (69.172 * max(cos(lat), 0.2))`. Each candidate station is evaluated only against locally co-located segments, and cumulative haversine mile markers are linearly scaled to match the routing provider's reported `distance_miles`.
4. **Finalized Fuel-Stop Algorithm (`fuel_planner.py`, pure Python):**
   Let route length be $D > 0$, tank capacity $R = 500$ miles, fuel economy $\text{MPG} = 10$, and corridor candidates sorted by mile marker $0 \le m_1 \le \dots \le m_n \le D$ with prices $p_i > 0$.
   * **`start_fuel_mode="full"`:**
     - If $D \le R$: return 0 stops and `$0.00`.
     - Model the start as virtual node $0$ at $m_0 = 0$ with $p_0 = 0$ and initial fuel $f = R$ (already full, 0 purchased).
     - Append virtual finish node $n+1$ at $m_{n+1} = D$ with $p_{n+1} = 0$.
     - From current node $i$ with remaining fuel $f \in [0, R]$:
       1. Identify all reachable nodes $j > i$ with $m_i < m_j \le m_i + R$. If none exist, raise `InfeasibleRouteError(m_i, min(next_mile, D))`.
       2. Look for the **earliest** reachable node $j$ with $p_j \le p_i$ (because $p_{\text{finish}} = 0 < p_i$ for all real stations, finish is chosen whenever reachable with no cheaper/equal station before it; at virtual start $p_0 = 0$, no real station satisfies $p_j \le 0$).
       3. **If such a node $j$ exists:** buy $\max(0, (m_j - m_i) - f)$ miles of fuel at node $i$ (emitting a stop only if purchased miles $> 0$ and $i$ is a real station), then advance to $j$ with fuel $\max(0, f - (m_j - m_i))$.
       4. **Otherwise (no node $\le p_i$ within $R$):** at virtual start $i = 0$ the tank is already full ($f = R$, 0 purchased); at any real station $i$, fill up to capacity $R$ by purchasing $R - f$ miles of fuel. Then advance to the **cheapest** reachable real station $k$ in $(m_i, m_i + R]$ (tie-break: earliest `mile_marker` so subsequent equal-price hops use step 2 cleanly) with arriving fuel $R - (m_k - m_i)$.
     - Repeat until reaching node $n+1$ (`finish`).
   * **`start_fuel_mode="empty"`:**
     - Find all corridor stations in $[0, \text{start\_empty\_radius\_miles}]$. If none exist, raise `InfeasibleRouteError(0.0, min(first_mile, D))`.
     - Select the cheapest station $s_0$ in that radius (tie-break: earliest `mile_marker`), initialize at $s_0$ with `fuel = 0` (crediting the initial positioning distance $m_{s_0}$ as purchased at $s_0$ so total gallons purchased equals $D / \text{MPG}$), and execute the identical greedy loop from $s_0$ to `finish`.
   * **Verification:** Unit tests compare `plan_fuel_stops` against an exact dynamic-programming solver across deterministic edge cases and randomized instances (including equal prices and both start modes).

## API Contract

### `POST /api/v1/route-plan/` (and `GET /api/v1/route-plan/?start=...&finish=...`)
* **Request body:** `{"start": "New York, NY", "finish": "Los Angeles, CA"}` (each 1–200 chars, supports `"City, ST"` or `"lat,lon"` or street address when `GEOCODER_FALLBACK != "none"`).
* **200 OK JSON:** Contains `start`, `finish`, `route` (`distance_miles`, `duration_hours`, `geometry` GeoJSON `LineString`), `vehicle`, `fuel_stops` (ordered array of `{stop_number, opis_id, name, address, city, state, lat, lon, mile_marker, distance_from_route_miles, price_per_gallon_usd, gallons_purchased, cost_usd}`), `summary` (`number_of_stops`, `total_gallons_purchased`, `fuel_consumed_gallons`, `total_fuel_cost_usd`), `map_url`, and `meta` (`routing_provider`, `external_api_calls`, `cached`, `processing_ms`, `assumptions`).
* **Errors:** `400` (`invalid_input`, `location_not_found`, `outside_usa`), `422` (`no_feasible_fuel_plan`, `route_not_found`), `502` (`routing_provider_error`), `503` (`routing_provider_unavailable`).

### `GET /api/v1/route-plan/map/?start=...&finish=...`
* Renders `fuelroute/map.html` using Leaflet + OpenStreetMap tiles (`© OpenStreetMap contributors`), embedding route/stop JSON via Django's `json_script` and DOM-escaped popups (XSS-safe).

### `GET /api/v1/health/`
* Returns `200 OK`: `{"status": "ok", "stations_total": int, "stations_geocoded": int, "places_total": int, "routing_provider": str}`.

## Alternatives Considered

* **Live External Station Geocoding (Nominatim / Google Maps):** Rejected due to Nominatim's 1 req/sec bulk prohibition, Google Maps billing requirements, and latency/call-budget constraints. Offline US Census Gazetteer Places matching achieves zero runtime geocoding calls; exit-level OSM `motorway_junction` parsing is deferred as a future accuracy enhancement.
* **Routing Providers (Valhalla / GraphHopper / Self-Hosted OSRM vs ORS + FOSSGIS OSRM):** Self-hosting OSRM/Valhalla requires multi-GB North America PBF builds impractical for a `< 5 min` reviewer setup; GraphHopper's free tier is more restrictive on daily calls. OpenRouteService (2,000 req/day free key) with FOSSGIS OSRM fallback provides direct GeoJSON output and zero-key fallback resilience.
* **PostgreSQL + PostGIS:** Rejected to keep local reviewer setup zero-config with SQLite; ~6,626 stations fit comfortably in memory.
* **Discretized DP in Production vs Greedy Solver:** Continuous partial-fill refuelling is solved directly by the greedy lookahead rule without tank quantization error; an exact DP solver is retained in unit tests as an oracle.

## Non-Functional Requirements

* **Latency Targets:** `< 1,000 ms` p95 uncached (external routing dependent); `< 100 ms` cached; corridor + fuel planner target `< 50 ms`.
* **Quota & Failure Handling:** `HTTP_TIMEOUT_SECONDS=8` (connect `3s`, read `8s`), DRF `AnonRateThrottle` (`60/min` default), and a cache-backed `ORS_COOLDOWN_SECONDS=60` cooldown after ORS `429`/5xx/timeout so consecutive requests fall back directly to OSRM in 1 call.
* **Security:** Secrets live only in git-ignored `.env`; `.env.example` holds empty placeholders; Leaflet popups use safe DOM construction (`textContent`) with Django `json_script`.

## Risks & Mitigations

1. **City-Centroid Geocoding Offset:** Rural interstate exits may sit several miles from their Census Place centroid, and ~5–15% of unincorporated junction names may not match Census Places. Mitigation: normalize Census place suffixes (`city`, `town`, `CDP`, `village`, `borough`) deterministically with priority ordering (`city > town > village > borough > CDP`) to avoid collisions, normalize common directional/title abbreviations (`N.`, `S.`, `E.`, `W.`, `St.`, `Ft.`, `Mt.`), log exact match rates, and return clear `422` diagnostics with `CORRIDOR_MILES` guidance on sparse gaps.
2. **SQLite Write Contention & Multi-Worker Memory:** SQLite handles single-node local evaluation cleanly; under concurrent multi-worker production loads, swap SQLite caches to Redis and move station indexing to PostGIS.
3. **Combined Provider Quota Exhaustion:** If both ORS and OSRM fail or rate-limit, return `503 routing_provider_unavailable` cleanly with no stack trace.

## Verification Plan

1. `python manage.py check` and `python manage.py migrate`.
2. `python manage.py load_us_places` and `python manage.py load_fuel_prices data/fuel-prices-for-be-assessment.csv` — verify 6,626 unique US stations, 620 Canadian rows skipped, and report exact geocoded match percentage.
3. `python manage.py test` — unit tests (CSV cleaning, geometry, corridor, DP-equivalence fuel planner, baseline superiority, polygon validation) and mocked DRF API tests (200/400/422/502/503, cache hit `external_api_calls == 0`, cooldown fallback, map HTML, health).
4. Live smoke checks on short (Dallas -> Houston), medium (Chicago -> Denver), and cross-country (New York -> Los Angeles) routes confirming timings, `external_api_calls`, and Leaflet map rendering.
