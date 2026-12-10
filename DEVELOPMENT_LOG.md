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
