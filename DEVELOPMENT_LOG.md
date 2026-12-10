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
