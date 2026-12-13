# Development Log — Spotter Fuel-Optimized Route API

This log records each implementation step chronologically, including architectural decisions, trade-offs, exact commands run, code explanations, problems hit, and interview talking points.

---

## Step 1: Project Setup, Design Review Resolution & Git Flow Init (2026-12-10, Dhaka)

**Goal:** Initialize the Django 6.1 + DRF 3.18 project structure, configure environment-driven settings and `.gitignore` (keeping secrets out of git), resolve all design-review findings in `docs/designs/spotter_fuel_route_api.md`, and establish Git Flow (`main`, `develop`, feature branches). Serves requirements R8 (latest stable Django) and R13 (clean GitHub repo).

**What was done:**
- Created an isolated Python 3.14 virtual environment (`.venv`) and installed pinned packages in `requirements.txt`: `Django==6.1.4`, `djangorestframework==3.18.3`, `requests==2.34.2`, and `python-dotenv==1.2.4`.
- Scaffolded the Django project (`spotter_fuel/`) and primary app (`fuelroute/`) with dedicated `services/` and `management/commands/` packages, plus `tests/`, `postman/`, and `.github/` issue/PR templates.
- Moved the canonical assessment dataset to `data/fuel-prices-for-be-assessment.csv` and ignored `.env`, `.venv/`, `db.sqlite3`, and local planning scratch files in `.gitignore`.
- Configured `spotter_fuel/settings.py` to load `.env` via `python-dotenv`, centralize domain defaults inside `FUEL_ROUTE_CONFIG`, and enable DRF `AnonRateThrottle` (`60/min` default) to protect quota-limited external routing APIs.
- Finalized `docs/designs/spotter_fuel_route_api.md` to specify exact greedy refuelling logic for both `full` and `empty` start modes, SQLite-backed caching (`RouteCache`/`GeocodeCache`), ORS cooldown behavior, contiguous-US polygon validation, and normalized polyline mile markers.
- Initialized Git Flow (`main` -> `develop` -> `feature/1-project-setup`).

**Why this approach:**
- Keeping domain parameters in a single `FUEL_ROUTE_CONFIG` dict backed by `.env` makes every operational assumption (`VEHICLE_RANGE_MILES`, `VEHICLE_MPG`, `CORRIDOR_MILES`, `START_FUEL_MODE`, `PRICE_STRATEGY`, `ROUTING_PROVIDER`) transparent and overridable in tests with `@override_settings`.
- Using SQLite + `python-dotenv` + standard `venv` ensures any reviewer can clone and run the project in under 5 minutes without installing Docker, PostgreSQL, or Redis.
- Using Git Flow (`main`, `develop`, `--no-ff` feature branch merges, and tagged `release/1.0.0`) creates an auditable engineering history.

**Alternatives considered:**
- *PostgreSQL + PostGIS:* Rejected because ~6,626 US stations fit easily in memory, and requiring PostGIS increases local reviewer setup friction.
- *Poetry / uv:* Rejected in favor of standard `venv` + `requirements.txt` so reviewers only need Python 3.12+.

**Trade-offs:**
- Gained zero-dependency local setup and strict secrets hygiene.
- Gave up native SQL spatial queries (compensated by an in-memory spatial grid index in Step 4).

**Commands run:**
```bash
git init -b main
python3 -m venv .venv
.venv/bin/pip install "Django>=6.1,<6.2" "djangorestframework>=3.18,<3.19" "requests>=2.32,<3.0" "python-dotenv>=1.0,<2.0"
.venv/bin/pip freeze > requirements.txt
.venv/bin/django-admin startproject spotter_fuel .
.venv/bin/python manage.py startapp fuelroute
.venv/bin/python manage.py check
```

**Code explained:**
- `spotter_fuel/settings.py`: Helper parsers (`_env_bool`, `_env_int`, `_env_float`) safely convert environment strings into typed settings with explicit defaults, avoiding truthiness bugs like `bool("false") == True`. `REST_FRAMEWORK` uses `JSONRenderer` by default and enables `AnonRateThrottle` so unauthenticated endpoints cannot burn through OpenRouteService's daily free quota.

**Problems hit and fixes:**
- *Problem:* The initial design draft left unresolved scratchpad notes around how the greedy algorithm handles the free 500-mile starting tank, lacked DRF rate throttling, and relied on a rectangular US bounding box that would accept Toronto/Windsor.
- *Fix:* Resolved every review finding in `docs/designs/spotter_fuel_route_api.md` before writing application code: formalized virtual-start greedy refuelling, added DRF throttling + SQLite `RouteCache` + ORS cooldown, and planned a contiguous-US ray-casting polygon check.

**Result / evidence:**
- `.venv/bin/python manage.py check` passed with 0 issues (`Django 6.1.4`, `DRF 3.18.3`).
- `git status` confirmed `.env` and `db.sqlite3` are untracked/ignored.

**Interview questions this step could prompt:**
1. *Q: Why did you choose Django 6.1 + DRF with SQLite instead of FastAPI or PostgreSQL/PostGIS?*
   A: The assessment specifically asked for the latest stable Django, so I used Django 6.1.4 with DRF 3.18.3 for clean request serialization, error handling, and built-in rate throttling. SQLite lets any reviewer clone the repo and run it locally in under five minutes with zero infrastructure setup. Because the dataset only has 6,626 unique US stations, keeping them in an in-memory spatial grid index delivers single-digit millisecond corridor queries without needing PostGIS.
2. *Q: How do you protect secrets and external API quotas in this setup?*
   A: Secrets like `ORS_API_KEY` and `DJANGO_SECRET_KEY` live exclusively in `.env`, which is listed in `.gitignore`, while `.env.example` commits empty placeholders so setup is self-documenting. For quota protection, I enabled DRF's `AnonRateThrottle` across both JSON and map endpoints, added persistent route/geocode caching, and planned a short cooldown fallback to OSRM if ORS returns rate-limit or server errors.

---

## Step 2: ORM Models, US Census Gazetteer Loader & OPIS CSV Ingestion (2026-12-10, Dhaka)

**Goal:** Define the SQLite schema (`Place`, `Station`, `RouteCache`, `GeocodeCache`) and implement idempotent offline management commands (`load_us_places` and `load_fuel_prices`) so stations have coordinates without runtime geocoding calls. Serves requirements R6, R10, and R11.

**What was done:**
- Created `fuelroute/models.py` with `Place`, `Station`, `RouteCache`, and `GeocodeCache`, plus `fuelroute/admin.py` and initial migration `fuelroute/migrations/0001_initial.py`.
- Implemented pure-Python cleaning and aggregation logic in `fuelroute/services/csv_loader.py`: strips trailing whitespace, repairs the UTF-8 mojibake apostrophe (`â€™` -> `'`), excludes the 13 Canadian province codes by default, groups by `OPIS Truckstop ID`, stores `price_min`, `price_median`, `price_max`, `price_row_count`, and selects `price` by configurable strategy (`min`, `median`, `mean`) while merging differing names/addresses deterministically (longest cleaned value, alphabetical tie-break).
- Extracted the 2025 US Census Bureau Gazetteer National Places dataset (48 contiguous US states + DC) into `data/us_places_gazetteer.csv` (31,540 raw rows, 1.3 MB) so reviewers can run completely offline; `load_us_places` also supports `--download` to re-fetch directly from `census.gov`.
- Built `load_us_places` (with deterministic Census suffix priority `city > town > village > borough > CDP` to prevent `(name, state)` collisions) and `load_fuel_prices` (matching normalized city names plus prefix/abbreviation variants like `St.`/`Saint`, `Ft.`/`Fort`, `N.`/`North`).

**Why this approach:**
- The OPIS CSV contains highway/exit descriptions (`"I-44, EXIT 283 & US-69"`) and zero coordinates. Joining normalized `(city, state)` against the public-domain US Census Gazetteer Places table geocodes stations offline in under a second with zero API rate limits.
- Storing `RouteCache` and `GeocodeCache` in SQLite (rather than process-local memory) keeps cached external lookups persistent across server reloads and multiple workers.

**Alternatives considered:**
- *Bulk-geocoding 6,626 stations through public Nominatim:* Rejected because Nominatim caps usage at 1 req/sec and prohibits bulk geocoding.
- *Storing both raw and stripped Census names in `Place`:* Rejected because duplicating rows inflates place counts and causes intra-batch unique constraint collisions.

**Trade-offs:**
- Gained 94.2% offline station coordinate coverage with zero external calls and sub-second idempotent reloads.
- Gave up exit-level road precision: rural interstate truckstops use their city centroid (offset by a few miles), and 381 stations in unincorporated junctions remain unmatched (`latitude=None`).

**Commands run:**
```bash
.venv/bin/python manage.py makemigrations fuelroute
.venv/bin/python manage.py migrate
.venv/bin/python manage.py load_us_places
.venv/bin/python manage.py load_fuel_prices data/fuel-prices-for-be-assessment.csv
.venv/bin/python manage.py load_fuel_prices data/fuel-prices-for-be-assessment.csv
```

**Code explained:**
- `strip_census_suffix` in `fuelroute/services/csv_loader.py`: Removes Census LSAD labels (`" city"`, `" town"`, `" CDP"`, etc.) and assigns a numeric priority rank. When a state has both `"Springfield city"` and `"Springfield CDP"`, `load_us_places` keeps the incorporated city centroid cleanly before calling `bulk_create(..., update_conflicts=True)`.
- `city_lookup_candidates`: Generates ordered fallback keys (exact normalized key -> expanded prefixes like `St.` -> `Saint`, `Ft.` -> `Fort` -> hyphen-to-space -> stripped trailing `"Township"`/`"Twp"`), raising offline station geocoding match rate above 94%.

**Problems hit and fixes:**
- *Problem:* The 2025 Census Gazetteer Places file switched from tab-delimited (`\t`) to pipe-delimited (`|`).
- *Fix:* Added `_detect_delimiter` in `load_us_places.py` so it seamlessly handles pipe, tab, and comma delimiters across both the bundled CSV and live `--download` archives.

**Result / evidence:**
- `load_us_places`: `Loaded 31331 contiguous US + DC places (rows_read=31540, base_name_collisions_resolved=209).`
- `load_fuel_prices`: `rows_read=8151, canada_skipped=620, unique_stations=6626, duplicates_collapsed=905, geocoded=6245 (94.2%), unmatched=381.`
- Second consecutive run produced identical counts (`Station.objects.count() == 6626`), confirming idempotency.
- Verified OPIS ID `71108`: `"Stuckey's Travel Center West"` (`Anahuac, TX`, `29.765163, -94.678502`).

**Interview questions this step could prompt:**
1. *Q: The dataset had no coordinates. How did you locate stations, and how accurate is it?*
   A: I joined each station's cleaned `(city, state)` offline against the US Census Bureau's 2025 Gazetteer Places file during `load_fuel_prices`, adding deterministic suffix stripping and common prefix expansions (`St.`, `Ft.`, `N.`). That matched 6,245 of 6,626 unique US stations (94.2%) offline in less than a second. Because it uses city centroids rather than exact highway exits, rural stops can be offset by a few miles—which works cleanly with a 5-mile corridor, and could be upgraded later with an offline OpenStreetMap `motorway_junction` exit lookup.
2. *Q: Why did you exclude Canadian stations and pick the lowest price for duplicate OPIS IDs?*
   A: The spec requires trips within the USA, and the 620 Canadian rows had a noticeably higher price distribution (median ~$4.45 vs ~$3.40 in the US), suggesting currency or unit differences. For the 568 US OPIS IDs appearing multiple times without timestamps, I kept `min`, `median`, `max`, and row count on every `Station` and defaulted to `min` as the most cost-effective interpretation—while making `PRICE_STRATEGY` configurable via CLI/env (`min`, `median`, `mean`).

---

## Step 3: Location Resolver, Contiguous-US Polygon Validation & Routing Service (2026-12-10, Dhaka)

**Goal:** Resolve US `start` and `finish` inputs with zero external calls for `"City, ST"` and `"lat,lon"`, reject non-US locations accurately, and fetch driving routes in a single external call via OpenRouteService with OSRM fallback, SQLite caching, and failure cooldown. Serves requirements R1, R7, R10, and R11.

**What was done:**
- Created `fuelroute/services/exceptions.py` defining typed domain errors mapped cleanly to HTTP statuses (`400` `location_not_found`/`outside_usa`, `422` `route_not_found`/`no_feasible_fuel_plan`, `502` `routing_provider_error`, `503` `routing_provider_unavailable`).
- Built `fuelroute/services/locations.py`:
  - Direct `"lat,lon"` parser (0 external calls).
  - Local `"City, ST"` and `"City, Full State Name"` lookup against SQLite `Place` (0 external calls), explicitly rejecting Canadian provinces and non-contiguous US states (`AK`, `HI`, territories).
  - Ray-casting `is_in_contiguous_usa(lat, lon)` check using a contiguous-US + DC border polygon verified against border cities (Detroit, Buffalo, El Paso, Brownsville, Key West, San Diego) and foreign neighbors (Toronto, Windsor, Vancouver, Montreal, Tijuana, Juarez, Matamoros).
  - Optional cached external geocoder fallback (`GeocodeCache` -> HeiGIT Pelias `/pelias/v1/search` or Nominatim, restricted to USA).
- Built `fuelroute/services/routing.py`:
  - `OpenRouteServiceProvider` (Directions V2 GeoJSON via `https://api.heigit.org/openrouteservice`) and `OSRMProvider` (FOSSGIS public OSRM fallback).
  - Provider-agnostic SQLite `RouteCache` keyed by 4-decimal-place rounded `(start, finish)` coordinates (~11 m) with TTL expiration and a 1,000-row cap, plus a cache-backed `ORS_COOLDOWN_SECONDS` cooldown on ORS failures/rate limits.

**Why this approach:**
- Resolving `"City, ST"` locally eliminates 2 external geocoding calls per request, leaving exactly **1 external Directions API call** on uncached routes and **0** on cached repeats (including when opening the Leaflet map page).
- Using a border polygon instead of a rectangular bounding box prevents accepting Canadian/Mexican border cities (e.g., Toronto `43.65, -79.38` sits inside a US bounding rectangle).
- Keying `RouteCache` by rounded coordinates without provider name ensures that after an ORS -> OSRM fallback, subsequent repeat or map requests still hit the cache with 0 external calls.

**Alternatives considered:**
- *Single rectangular US lat/lon bounding box:* Rejected because it falsely passes Toronto, Windsor, Ottawa, and northern Mexican cities.
- *Django `LocMemCache` for routes:* Rejected because dev-server reloads or multi-worker WSGI processes evict routes and trigger redundant external API calls when rendering the map URL.

**Trade-offs:**
- Gained zero-call local city resolution, accurate US border checks, persistent cross-reload caching, and resilient ORS -> OSRM failover.
- Gave up street-address resolution without external calls (street addresses fall back once to cached Pelias/Nominatim, still within the 2–3 call acceptable ceiling).

**Commands run:**
```bash
.venv/bin/python manage.py shell -c '...' # verified polygon on 16 US + 12 non-US border cities and 31,331 DB places
.venv/bin/python manage.py shell -c '...' # verified live ORS route fetch + SQLite RouteCache hit
```

**Code explained:**
- `_point_in_polygon` in `fuelroute/services/locations.py`: Standard ray-casting algorithm that counts edge crossings from `(lon, lat)` to `+infinity`. Ocean edges include a modest offshore margin so coastal towns pass, while northern and southern land borders hug the US–Canada and US–Mexico lines closely.
- `get_cached_or_fetch_route` in `fuelroute/services/routing.py`: Short-circuits identical start/finish locally (0 calls), checks `RouteCache`, tries ORS unless the ORS cooldown flag is active, records cooldown and falls back once to OSRM on upstream timeout/429/5xx, and stores the route with TTL pruning.

**Problems hit and fixes:**
- *Problem 1:* Initial live test against `https://api.openrouteservice.org` returned **HTTP 410 Gone** (`api.openrouteservice.org` was deprecated in favor of `api.heigit.org` as of 2026-11-24). Also, our initial `400 <= status < 500` branch misclassified `410` as `RouteNotFoundError` instead of triggering OSRM fallback.
- *Fix 1:* Verified and updated defaults in `.env`, `.env.example`, and `settings.py` to `ORS_BASE_URL=https://api.heigit.org/openrouteservice` and `ORS_GEOCODE_URL=https://api.heigit.org/pelias/v1/search` (both confirmed HTTP 200 live), and reclassified `408`/`410`/`429` as `RoutingProviderUnavailableError` so OSRM fallback activates automatically.
- *Problem 2:* Initial polygon vertices clipped Detroit (`42.3314, -83.0458`) and Brownsville (`25.9017, -97.4975`) and ~300 coastal towns.
- *Fix 2:* Refined Detroit River / Rio Grande vertices and widened open-ocean coastal margins; verified 0 false negatives across 16 major/border US cities, 0 false positives across 12 foreign/non-contiguous cities, and 99.35% coverage of all 31,331 DB places.

**Result / evidence:**
- Live ORS check (`Dallas, TX -> Houston, TX`):
  - Call 1: `openrouteservice`, `238.70 mi`, `3.79 hr`, `1,450` polyline points, `cached=False`, `external_calls=1`.
  - Call 2: `openrouteservice`, `238.70 mi`, `cached=True`, `external_calls=0`.

**Interview questions this step could prompt:**
1. *Q: How do you guarantee at most one external routing API call per uncached request and zero on repeats?*
   A: Standard `"City, ST"` inputs resolve locally from our SQLite `Place` table loaded from the US Census Gazetteer, and `"lat,lon"` inputs parse directly—both taking zero external calls. That leaves a single Directions API call to OpenRouteService (or OSRM fallback) for an uncached route. We then store the GeoJSON polyline, distance, and duration in SQLite `RouteCache` keyed by 4-decimal-place rounded coordinates, so both repeated API calls and the Leaflet map view hit the cache with zero external calls.
2. *Q: What happens if OpenRouteService goes down or hits its 40 req/min rate limit?*
   A: The provider wrapper enforces a 3-second connect / 8-second read timeout and maps `429`, `408`, `410`, timeouts, and `5xx` errors to `RoutingProviderUnavailableError`. When that happens, `RouteService` sets a short 60-second cooldown flag in Django's cache and falls back once to the public FOSSGIS OSRM server. During the cooldown window, subsequent uncached requests route straight to OSRM in one call instead of waiting on a failing primary provider.

---

## Step 4: Geometry Helpers, Spatial Corridor Index & Pure-Python Fuel Planner (2026-12-10, Dhaka)

**Goal:** Build pure-Python spherical/planar geometry helpers, an in-memory spatial grid index over geocoded US stations, a segment-indexed corridor filter, and a cost-optimal greedy fuel-stop planner verified against an exact dynamic-programming oracle. Serves requirements R3, R4, R5, and R10.

**What was done:**
- Built `fuelroute/services/geometry.py` (pure Python `math`, zero Django imports): `haversine_miles`, `cumulative_route_miles` (proportionally scaled to the provider's reported `distance_miles` to eliminate 1–3% haversine drift), and `point_to_segment_miles` using a local equirectangular projection centered at each segment midpoint.
- Built `fuelroute/services/station_index.py`: thread-safe lazy `StationIndex` loading all geocoded US stations into immutable `StationRecord` frozen dataclasses bucketed into a `1° × 1°` grid (`math.floor(lat)`, `math.floor(lon)`), automatically refreshing if the DB geocoded count changes.
- Built `fuelroute/services/corridor.py`: `find_corridor_stations` indexes polyline segments into intersecting `1°` grid cells expanded by `corridor_miles / 69.172` (latitude) and `corridor_miles / (69.172 * max(cos(lat), 0.2))` (longitude), so each station is checked only against locally nearby segments.
- Built `fuelroute/services/fuel_planner.py` (100% pure Python, zero Django imports): `plan_fuel_stops` deduplicates stations sharing identical mile markers (keeping the cheapest) and solves the continuous partial-fill fixed-path refuelling problem for both `START_FUEL_MODE="full"` and `START_FUEL_MODE="empty"`.

**Why this approach:**
- Segment-to-cell indexing avoids evaluating all ~6,245 stations against all ~19,456 vertices of a cross-country polyline (`O(N_stations × N_segments)`), keeping NY -> LA corridor extraction around ~59 ms in plain Python without requiring PostGIS or NumPy.
- Keeping `fuel_planner.py` pure Python with zero Django imports makes it trivially unit-testable, fast (~0.3 ms for 319 candidates), and straightforward to walk through line by line in an interview.

**Alternatives considered:**
- *Route bounding-box scan over all stations vs every segment:* Rejected because a cross-country bounding box spans most of the US, causing thousands of stations to loop across ~20,000 segments.
- *Discretized DP in production:* Rejected due to `O(N × R)` complexity and discretization error; kept exclusively as a unit-test verification oracle.

**Trade-offs:**
- Gained ~60 ms cross-country corridor search, sub-millisecond optimal planning, exact equivalence with DP, and zero external GIS dependencies.
- Gave up road-network detour routing to stations off the highway (documented clearly in `meta.assumptions`).

**Commands run:**
```bash
.venv/bin/python manage.py shell -c '...' # 500-trial randomized DP equivalence check
.venv/bin/python manage.py shell -c '...' # NY -> LA live corridor + fuel planner benchmark
```

**Code explained:**
- `plan_fuel_stops` in `fuelroute/services/fuel_planner.py`: Models virtual start (in `full` mode) at mile `0` with price `$0` and full 500-mile tank, and virtual finish at `total_miles` with price `$0`. At each node:
  1. Find the earliest reachable node within 500 miles that is **strictly cheaper** (`price < current_price`, including finish at `$0`). If found, buy only `max(0, dist - current_fuel)` and drive there.
  2. If no strictly cheaper node is within 500 miles, check for the **farthest equal-price** station within 500 miles and buy just enough to reach it (preserves exact optimal cost while eliminating redundant stops at identical-price stations).
  3. Otherwise (current station is strictly cheapest within 500 miles), fill the tank completely to 500 miles (0 purchased at virtual start) and drive to the cheapest reachable station ahead.

**Problems hit and fixes:**
- *Problem:* Initially checking `price <= current_price` and picking the *earliest* match caused consecutive stops at equal-price stations (e.g., `$2.899` in St. Louis -> Springfield -> Joplin) for the exact same total dollar cost.
- *Fix:* Split Case A into (A1) earliest strictly cheaper station and (A2) farthest equal-price station. Re-ran 500 randomized trials against the exact DP oracle (0 mismatches) and reduced NY -> LA from 12 stops to 10 stops at identical optimal cost (`$681.58`).

**Result / evidence:**
- 500-trial randomized DP equivalence check: `mismatches = 0`.
- Real cross-country benchmark (`New York, NY -> Los Angeles, CA`, `2,809.1 mi`, `19,456` polyline points):
  - `StationIndex` load (6,245 stations): `30.6 ms` (cached in memory thereafter).
  - Corridor search (319 candidates within 5 mi): `59.1 ms`.
  - Fuel planner: `0.3 ms` -> **10 stops**, `230.907 gal` purchased (+ `50.0 gal` free full starting tank = `280.907 gal`), total cost **`$681.58`** (fills full 50-gallon tank at Amarillo, TX `$2.84567/gal` and finishes in LA without purchasing expensive California fuel).

**Interview questions this step could prompt:**
1. *Q: Explain your fuel-stop algorithm and why the greedy choice is optimal.*
   A: It solves the classic fixed-path gas station problem with continuous partial fills. At any station, you never want to buy fuel if a cheaper station (or the finish) is reachable within your 500-mile tank, so you buy only enough to get to the earliest strictly cheaper station ahead. Conversely, if no cheaper station exists within 500 miles, the current station is the cheapest place to buy for the next 500 miles, so you fill up completely and drive to the cheapest reachable station ahead. I verified this exactness by comparing it against a dynamic-programming oracle across 500 randomized instances with zero mismatches.
2. *Q: How did you make corridor matching fast over 19,000+ polyline points in plain Python without PostGIS?*
   A: I load the 6,245 geocoded stations into a 1-degree spatial grid in memory once, using `math.floor(lat)` and `math.floor(lon)`. For each route, I index only the polyline segments into the grid cells they intersect (accounting for longitude narrowing via `cos(lat)`), so each station is checked only against nearby highway segments rather than the whole polyline. On a 2,809-mile NY-to-LA route with 19,456 vertices, that takes ~59 milliseconds in pure Python.

---

## Step 5: Shared Orchestration, DRF API Endpoints & Leaflet Map View (2026-12-10, Dhaka)

**Goal:** Wire the full resolve -> route -> corridor -> fuel-plan pipeline into `POST`/`GET /api/v1/route-plan/`, `GET /api/v1/route-plan/map/`, and `GET /api/v1/health/`, with DRF throttling, structured error payloads, stage timing logs, and an XSS-safe Leaflet HTML map. Serves requirements R1, R2, R10, and R11.

**What was done:**
- Created `fuelroute/services/planner.py` exposing a single shared `build_route_plan(start_input, finish_input)` orchestrator used by both JSON and map views, logging per-stage timings (`resolve`, `route`, `corridor`, `plan`, `total`) and generating explicit `meta.assumptions`.
- Created `fuelroute/serializers.py` (`RoutePlanRequestSerializer`) validating non-empty trimmed `start` and `finish` inputs (max 200 chars).
- Created `fuelroute/views.py` and `fuelroute/urls.py`:
  - `RoutePlanView` (`POST` + `GET /api/v1/route-plan/`): validates input, calls `build_route_plan`, attaches absolute `map_url`, and maps `FuelRouteError` subclasses cleanly to HTTP `400`, `422`, `502`, or `503`.
  - `RouteMapView` (`GET /api/v1/route-plan/map/`): DRF `APIView` with `TemplateHTMLRenderer` and inherited `AnonRateThrottle`, reusing cached routes (`external_api_calls == 0`).
  - `HealthView` (`GET /api/v1/health/`): unthrottled operational check returning DB counts and active routing provider configuration (without exposing secrets).
- Created `fuelroute/templates/fuelroute/map.html`: responsive sidebar + Leaflet 1.9.4 map over OpenStreetMap tiles (`© OpenStreetMap contributors`), green start marker, red finish marker, clickable numbered fuel-stop markers with popups, and safe `json_script` + DOM `textContent` rendering.

**Why this approach:**
- Extracting `build_route_plan` prevents drift between the JSON endpoint and the HTML map endpoint and guarantees both benefit identically from SQLite `RouteCache` and DRF throttling.
- Using Django's `json_script` template filter paired with `document.createElement` + `textContent` in `map.html` eliminates XSS vectors from station names or query parameters.
- Skipping `find_corridor_stations` when `START_FUEL_MODE="full"` and `distance_miles <= max_range_miles` shaves ~20–60 ms off short trips.

**Alternatives considered:**
- *Plain Django `View` for `RouteMapView`:* Rejected because bypassing DRF would leave `/api/v1/route-plan/map/` unprotected by `AnonRateThrottle`.
- *String-interpolated HTML popups in Leaflet:* Rejected due to XSS risk if any upstream geocoder label or station name contains HTML characters.

**Trade-offs:**
- Gained DRY orchestration, consistent throttling, XSS-safe map rendering, and sub-70 ms cached cross-country responses.
- Gave up server-side PNG map snapshots (the browser loads OpenStreetMap tiles directly via Leaflet).

**Commands run:**
```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py shell -c '...' # smoke-tested health, Dallas->Houston, Chicago->Denver, NY->LA, and Leaflet map view
```

**Code explained:**
- `build_route_plan` in `fuelroute/services/planner.py`: Runs the 4 stages sequentially with `time.perf_counter()` instrumentation, short-circuits corridor scanning when a full starting tank already covers the entire trip, and returns a single JSON-serializable dict consumed by both `RoutePlanView` and `RouteMapView`.
- `buildTextPopup` in `fuelroute/templates/fuelroute/map.html`: Builds popup DOM nodes via `textContent` rather than raw HTML concatenation, and converts GeoJSON `[lon, lat]` coordinates to Leaflet's `[lat, lon]` order before calling `map.fitBounds`.

**Problems hit and fixes:**
- None during Step 5; all three routes and the Leaflet map rendered cleanly on first pass.

**Result / evidence:**
- `GET /api/v1/health/` -> `200` (`stations_total=6626`, `stations_geocoded=6245`, `places_total=31331`).
- `POST /api/v1/route-plan/` (`Dallas, TX -> Houston, TX`, `238.7 mi`) -> `200`, `0 stops`, `$0.00`, `cached=True`, `external_api_calls=0`, `processing_ms=2.57`.
- `POST /api/v1/route-plan/` (`Chicago, IL -> Denver, CO`, `1000.74 mi`) -> `200`, `2 stops`, `$145.33`, `cached=False`, `external_api_calls=1`, `corridor=48.1 ms`, `plan=0.2 ms`.
- `POST /api/v1/route-plan/` (`New York, NY -> Los Angeles, CA`, `2809.08 mi`) -> `200`, `10 stops`, `$681.58`, `cached=True`, `external_api_calls=0`, `processing_ms=64.8`.
- `GET /api/v1/route-plan/map/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA` -> `200` HTML with Leaflet + `route-plan-data`, `external_api_calls=0`, `processing_ms=66.7`.

**Interview questions this step could prompt:**
1. *Q: Why does opening `map_url` make zero extra external routing calls?*
   A: `RouteMapView` calls the exact same `build_route_plan` service as `RoutePlanView`, which checks our persistent SQLite `RouteCache` keyed by 4-decimal-place rounded `(start, finish)` coordinates. Since the JSON request just cached the route polyline, opening `map_url` in a browser hits `RouteCache` directly and renders in ~65 ms with zero outbound HTTP calls.
2. *Q: How did you prevent XSS vulnerabilities on the Leaflet map page?*
   A: Instead of interpolating JSON or station names into inline script or HTML strings, the template embeds `route_data` using Django's built-in `json_script` filter (which escapes `</script>` and HTML control characters) and constructs every popup and sidebar list item via `document.createElement` and `textContent`.

---

## Step 6: Automated Test Suite & Live HTTP Smoke Verification (2026-12-10, Dhaka)

**Goal:** Build comprehensive unit and mocked API tests covering CSV cleaning, geometry, spatial corridor indexing, exact DP fuel-planner equivalence, naive baseline comparison, error codes, caching, ORS cooldown failover, and Leaflet XSS safety, then verify live HTTP endpoints. Serves requirements R1–R11.

**What was done:**
- Removed the empty scaffold `fuelroute/tests.py` and added 4 focused test modules under `tests/`:
  - `tests/test_csv_loader.py` (5 tests): whitespace/mojibake cleaning, Census suffix priority, prefix expansions, Canada exclusion, OPIS ID deduplication (`min`/`median`/`mean`), and management command idempotency.
  - `tests/test_geometry_and_corridor.py` (5 tests): haversine NY–LA check, point-to-segment distance & endpoint clamping, cumulative mile normalization, corridor inclusion (2 mi) vs exclusion (8 mi), and contiguous-US polygon validation against 8 US and 10 foreign/non-contiguous points.
  - `tests/test_fuel_planner.py` (10 tests): short trip <= 500 mi, zero-distance trip, 1,200-mile gap invariant, skip-expensive-for-cheaper, fill-before-expensive-stretch, co-located/equal-price deduplication, `empty` start mode, infeasible gap error, **100-trial randomized DP equivalence check**, and superiority over a naive "refuel at every station" baseline.
  - `tests/test_api.py` (7 tests): mocked `APITestCase` verifying `health/`, short POST, multi-stop POST/GET/Map sharing exactly 1 external call across 3 requests, XSS escaping in `map.html`, `400` (`invalid_input`, `outside_usa`, `location_not_found`), `422` (`no_feasible_fuel_plan`), ORS -> OSRM failover + cooldown, and `502`/`503` provider failures.
- Ran live `runserver` + `curl` HTTP smoke checks across health, short trip, cross-country trip, map view, and `400` error cases.

**Why this approach:**
- Mocking the routing provider in `tests/test_api.py` makes the entire 27-test suite deterministic, offline-safe, and fast (0.11 s), while separate live `curl` checks validate real OpenRouteService JSON parsing and real HTTP latency.
- Including both a 100-trial exact DP oracle and a naive baseline test directly proves optimality rather than only asserting non-empty output.

**Alternatives considered:**
- *Live network calls inside Django unit tests:* Rejected because unit tests would flake on network issues, consume ORS quota, and fail in offline CI environments.

**Trade-offs:**
- Gained 0.11-second deterministic test execution covering all critical invariants and error mappings.
- Requires separate manual/live smoke checks whenever upstream provider API URLs or payloads change (which already proved valuable in Step 3 when catching HeiGIT's `410 Gone` domain migration).

**Commands run:**
```bash
rm -f fuelroute/tests.py
.venv/bin/python manage.py test -v 2
# Live runserver + curl smoke checks on 127.0.0.1:8019
```

**Code explained:**
- `_exact_dp_cost` in `tests/test_fuel_planner.py`: Evaluates minimum cost over `(station_index, integer_fuel_miles)` states in `0..500`. Comparing `plan_fuel_stops` against `_exact_dp_cost` across 100 random instances with repeated equal prices guarantees both feasibility detection and optimal cost match exact dynamic programming.
- `test_long_trip_caches_across_post_get_and_map_with_single_external_call` in `tests/test_api.py`: Sends `POST /api/v1/route-plan/`, `GET /api/v1/route-plan/`, and `GET /api/v1/route-plan/map/` in sequence, asserting `mock_ors.call_count == 1` and verifying `<script>FUEL</script>` inside a station name is escaped by `json_script`.

**Problems hit and fixes:**
- None; all 27 automated tests and all 6 live HTTP smoke checks passed on the first run.

**Result / evidence:**
- `Ran 27 tests in 0.109s — OK`.
- Live HTTP smoke checks (`127.0.0.1:8019`):
  - `GET /api/v1/health/` -> `200 OK` (`6,626` stations, `6,245` geocoded, `31,331` places).
  - `POST /api/v1/route-plan/` (`Dallas, TX -> Houston, TX`) -> `200 OK`, `238.7 mi`, `0 stops`, `$0.00`, `cached=True`, `calls=0`, `7.21 ms`.
  - `POST /api/v1/route-plan/` (`New York, NY -> Los Angeles, CA`) -> `200 OK`, `2,809.08 mi`, `10 stops`, `$681.58`, `cached=True`, `calls=0`, `100.43 ms` (cold `StationIndex` load on fresh process; `85.7 ms` for subsequent `GET /api/v1/route-plan/map/`).
  - `POST` with `Toronto, ON` -> `400 outside_usa`; missing `finish` -> `400 invalid_input`.

**Interview questions this step could prompt:**
1. *Q: How did you verify your fuel-stop planner is actually cost-optimal rather than just returning valid stops?*
   A: I wrote an exact dynamic-programming solver over `(station_index, fuel_remaining_miles)` states in `tests/test_fuel_planner.py` and ran 100 randomized test instances (including frequent equal prices and infeasible gaps) asserting that our greedy algorithm matches the exact DP minimum cost and infeasibility decisions every time. I also added a comparison test proving it beats a naive "refuel at every reachable station" heuristic.
2. *Q: How do you test external provider failures and caching without hitting OpenRouteService during `manage.py test`?*
   A: In `tests/test_api.py`, I patch `OpenRouteServiceProvider.get_route` and `OSRMProvider.get_route` with realistic `RouteResult` fixtures and verify exact `call_count` across `POST`, `GET`, and `map/` requests (`call_count == 1`), ORS-to-OSRM failover + cooldown behavior, and `502`/`503` error payloads.

---

## Step 7: README, Postman Collection & System-Design Talking Points (2026-12-10, Dhaka)

**Goal:** Deliver a clear `< 5 min` reviewer `README.md`, an importable Postman v2.1 collection covering happy paths and error cases, and complete the interview-prep system-design summary in `DEVELOPMENT_LOG.md`. Serves requirements R12 and R13.

**What was done:**
- Wrote `README.md` with `< 5 min` quickstart, API contract + real sample response, error code table, architecture overview, assumptions table, real measured timings, test command, limitations/scaling path, and required OSM/HeiGIT/OSRM/Census attributions.
- Created `postman/Spotter_Fuel_Route.postman_collection.json` with 9 demo requests (`health`, short/medium/cross-country `POST`, cached `GET`, coordinate input, Leaflet map URL, missing field `400`, outside USA `400`) parameterized with `{{base_url}}`.
- Added the final **System-design talking points** section below for rapid interview review.

**Why this approach:**
- Providing a ready-to-import Postman collection and copy-pasteable quickstart commands minimizes reviewer friction and maps directly to the 5-minute Loom walkthrough sequence.

**Alternatives considered:**
- *Auto-generated OpenAPI schema only:* Helpful for browsing, but a curated Postman collection with realistic US routes and error cases directly satisfies the Loom demo requirement.

**Trade-offs:**
- Kept documentation concise and strictly backed by measured local timings and real response payloads.

**Commands run:**
```bash
.venv/bin/python -m json.tool postman/Spotter_Fuel_Route.postman_collection.json > /dev/null
```

**Code explained:**
- `postman/Spotter_Fuel_Route.postman_collection.json`: Uses collection variable `{{base_url}}` (`http://localhost:8000`) and sequences requests so demonstrating request #4 (cross-country POST, 1 API call) followed by #5 (cached GET, 0 API calls) and #7 (Leaflet map, 0 API calls) showcases caching live.

**Problems hit and fixes:**
- None.

**Result / evidence:**
- Validated JSON syntax of Postman collection; verified all commands and sample outputs in `README.md` match live execution.

**Interview questions this step could prompt:**
1. *Q: What are the top three improvements you would make with more time?*
   A: First, I would add offline exit-level geocoding by matching `I-xx, EXIT n` station addresses against OpenStreetMap `highway=motorway_junction` nodes to replace city centroids and recover the remaining 5.8% unmatched stations. Second, I would model off-highway detour fuel/time penalties for stations near the edge of the 5-mile corridor. Third, for multi-instance production deployment, I would swap SQLite caches to Redis and move station spatial indexing to PostgreSQL with PostGIS `ST_DWithin`.

---

## Step 8: Docker & Docker Compose Packaging with Auto-Bootstrap (2026-12-10, Dhaka)

**Goal:** Package the application for one-command Docker Compose execution (`docker compose up --build`) running Gunicorn as a non-root user with persistent SQLite storage and automatic first-boot migrations/data seeding. Serves requirements R10 and R13.

**What was done:**
- Added `gunicorn==25.3.0` to `requirements.txt` and added optional `DJANGO_DB_PATH` support in `spotter_fuel/settings.py` so SQLite persists inside a named Docker volume (`/app/var/db.sqlite3`).
- Created `Dockerfile` (`python:3.13-slim`, non-root `appuser`, `HOME=/tmp`, built-in `HEALTHCHECK` hitting `/api/v1/health/`), `.dockerignore`, `docker-entrypoint.sh` (auto-runs `migrate`, `load_us_places`, and `load_fuel_prices` when tables are empty), and `docker-compose.yml`.
- Updated `README.md` with Docker Compose as Option A (one-command quick start) alongside local venv setup.

**Why this approach:**
- Reviewers can clone the repository and run `docker compose up --build` without installing a matching local Python version or manually running management commands, while keeping cached routes persistent across container restarts via the `spotter_sqlite` named volume.
- Running Gunicorn (`--workers 2 --threads 4`) as a non-root user (`appuser`) mirrors production hygiene rather than running `manage.py runserver` as root.

**Alternatives considered:**
- *Baking pre-built `db.sqlite3` into the image layer:* Rejected because committing or baking mutable SQLite files prevents clean schema migrations and bloats image layers; first-boot seeding in `docker-entrypoint.sh` takes ~2 seconds and persists in a volume.

**Trade-offs:**
- Gained zero-setup reviewer onboarding and isolated reproducible runtime.
- Slightly longer first container start (~2 s) while loading 31,331 places and 6,626 stations into the fresh volume.

**Commands run:**
```bash
docker compose build
docker compose up -d
curl -s http://127.0.0.1:8000/api/v1/health/
docker compose run --rm --entrypoint "" api python manage.py test -v 1
docker compose down -v
```

**Code explained:**
- `docker-entrypoint.sh`: Invokes `python -c "import os, django; ...; django.setup()"` instead of `manage.py shell -c` so Django 6.1's automatic shell import banner does not pollute stdout checks when verifying whether `Place` and `Station` tables need seeding.

**Problems hit and fixes:**
- *Problem:* Gunicorn 25.3.0 logged `[ERROR] Control server error: [Errno 13] Permission denied: '/nonexistent'` because `adduser --system` assigns `/nonexistent` as `$HOME`.
- *Fix:* Set `ENV HOME=/tmp` in `Dockerfile`, eliminating the control-socket permission error cleanly.

**Result / evidence:**
- Clean `docker compose up -d` auto-loaded `31,331` places and `6,245 / 6,626 (94.2%)` geocoded stations, returned `200 OK` on `/api/v1/health/` and `POST /api/v1/route-plan/` (`Dallas, TX -> Houston, TX`, `238.7 mi`, `calls=1`), and passed all **27 tests in 0.106s** inside the container.

**Interview questions this step could prompt:**
1. *Q: Why use a shared SQLite `RouteCache` volume with multi-worker Gunicorn instead of Django's `LocMemCache`?*
   A: With `--workers 2`, `LocMemCache` is isolated per worker process—so Worker 1 caching `POST /api/v1/route-plan/` would still cause a cache miss and redundant external API call if Worker 2 handled `GET /api/v1/route-plan/map/`. Persisting `RouteCache` in SQLite on the shared volume guarantees both workers share cached routes with zero extra external calls.

---

## Step 9: OpenAPI 3.0 Schema & Swagger UI / ReDoc Integration (2026-12-13, Dhaka)

**Goal:** Add interactive OpenAPI 3.0 documentation (Swagger UI and ReDoc) via `drf-spectacular` so reviewers and demo viewers can test endpoints directly in the browser alongside Postman.

**What was done:**
- Installed `drf-spectacular==0.30.0` (pinned in `requirements.txt`) and registered `"drf_spectacular"` + `DEFAULT_SCHEMA_CLASS = "drf_spectacular.openapi.AutoSchema"` in `spotter_fuel/settings.py`.
- Added explicit OpenAPI response/error serializers in `fuelroute/serializers.py` and `@extend_schema` annotations with preset request examples (`New York -> Los Angeles`, `Chicago -> Denver`, `Dallas -> Houston`) in `fuelroute/views.py`.
- Mounted `/api/schema/`, `/api/docs/` (Swagger UI), and `/api/redoc/` in `spotter_fuel/urls.py`, updated `README.md`, and added `test_openapi_schema_swagger_and_redoc_endpoints` to `tests/test_api.py`.

**Why this approach:**
- `drf-spectacular` generates a standards-compliant OpenAPI 3.0.3 schema cleanly from DRF views and serializers without altering runtime JSON serialization overhead (response serializers are used strictly for schema generation).

**Commands run:**
```bash
.venv/bin/python manage.py spectacular --validate --fail-on-warn
.venv/bin/python manage.py test -v 2
```

**Result / evidence:**
- OpenAPI schema validated with 0 warnings.
- All 28 automated tests passed, and Docker Compose served `/api/docs/`, `/api/redoc/`, and `/api/schema/` with HTTP 200.

---

## System-Design Talking Points

### 1. Architecture & Component Responsibilities
```text
Client (Postman / Browser)
   ├─ POST/GET /api/v1/route-plan/ ──► RoutePlanView (DRF AnonRateThrottle + Serializer)
   ├─ GET /api/v1/route-plan/map/  ──► RouteMapView  (DRF AnonRateThrottle + Leaflet HTML)
   │                                         │
   │                                         ▼ (shared build_route_plan)
   │                                   LocationResolver  (lat,lon -> local Place -> cached fallback -> US polygon)
   │                                         ▼
   │                                   RouteService      (SQLite RouteCache -> ORS + 60s cooldown -> OSRM)
   │                                         ▼
   │                                   CorridorFilter    (segment-indexed 1° floor grid -> planar point-to-segment)
   │                                         ▼
   │                                   FuelPlanner       (pure-Python exact greedy lookahead solver)
   └─ GET /api/v1/health/ ───────────► HealthView        (DB station/place counts + routing provider status)
```

### 2. Data Pipeline
`data/fuel-prices-for-be-assessment.csv` (8,151 rows, no coordinates) -> strip whitespace & fix mojibake (`Stuckeyâ€™s`) -> skip 620 Canadian rows -> group by `OPIS Truckstop ID` (collapse 905 duplicate US rows into `price_min`, `price_median`, `price_max`, `price_row_count`) -> offline join on normalized `(city, state)` + prefix expansions against 31,331 US Census Gazetteer places -> bulk upsert 6,626 US stations into SQLite (`6,245` geocoded = **94.2%**) -> lazy-loaded immutable in-memory `StationIndex` (`1° × 1°` spatial grid).

### 3. External Dependencies & Failure Handling
- **Primary routing:** OpenRouteService Directions V2 (`https://api.heigit.org/openrouteservice`, 2,000 req/day, 40 req/min free key).
- **Fallback routing:** FOSSGIS public OSRM (`https://routing.openstreetmap.de/routed-car`, no key, 1 req/s best-effort).
- **Resilience:** Explicit `(3s connect, 8s read)` timeouts, DRF `AnonRateThrottle` (`60/min`), persistent SQLite `RouteCache` (4-decimal rounded coords, 24h TTL, capped at 1,000 rows), and a 60-second ORS cooldown on `429`/5xx/timeout so consecutive uncached requests skip straight to OSRM in 1 call. Clean error mapping (`400`/`422`/`502`/`503`) with zero stack traces.

### 4. Algorithm Summary & Complexity
- **Corridor extraction:** Segment-to-grid indexing over `1°` floor cells with `cos(lat)` longitude margin; evaluates only locally co-located station/segment pairs and linearly normalizes haversine cumulative miles to match provider road distance (`~48–60 ms` on 19,456-vertex cross-country routes).
- **Fuel-stop optimization:** Classic fixed-path continuous partial-fill gas station greedy algorithm (`O(N²)` worst-case on `N <= ~350` corridor stations -> **`0.3 ms`**):
  - Virtual full-tank start (`mile=0, price=0, fuel=500`) and finish (`mile=D, price=0`).
  - Buy just enough to reach the **earliest strictly cheaper** reachable node, or if none exists, the **farthest equal-price** station; if current station is strictly cheapest within 500 miles, fill to 500 miles and advance to the cheapest reachable station ahead.
  - Verified exact against a dynamic-programming oracle across 100+ randomized test cases (0 mismatches).

### 5. Measured Performance
- Cold `StationIndex` load (6,245 stations): **30.6 ms** (once per process).
- Short trip (`Dallas, TX -> Houston, TX`, 238.7 mi): **2.6 ms** cached (0 stops, $0.00).
- Medium trip (`Chicago, IL -> Denver, CO`, 1,000.7 mi): **48.1 ms** corridor + **0.2 ms** plan (2 stops, $145.33; 1 ORS call uncached).
- Cross-country (`New York, NY -> Los Angeles, CA`, 2,809.1 mi, 19,456 pts): **64.8 ms** cached (10 stops, $681.58, 0 external calls); **66.7 ms** for Leaflet map HTML.

### 6. Assumptions & Limitations
- Starts full (500 miles unbilled; configurable `START_FUEL_MODE=empty`), partial fills allowed, 0 reserve required at finish, 5-mile straight-line corridor with 0 detour miles added, lowest listed price per duplicate OPIS ID (`PRICE_STRATEGY=min`), contiguous 48 states + DC only.
- City-centroid geocoding offsets rural interstate stops by a few miles and leaves 381 unincorporated stations unmatched.

### 7. Scaling Path
- **More stations / live price feeds:** Store stations in PostgreSQL + PostGIS with a `GIST` geography index (`ST_DWithin`), update prices asynchronously via Celery/cron worker ingestion.
- **High traffic / multi-worker WSGI:** Move `RouteCache`, `GeocodeCache`, and DRF throttle counters to Redis; precompute popular interstate corridors; self-host OSRM/Valhalla North America graph inside the VPC to remove external rate limits entirely.
