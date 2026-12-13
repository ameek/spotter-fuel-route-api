# Changelog

All notable changes to this project follow Conventional Commits and Git Flow.

## [1.2.0] - 2026-12-13

### Added
- **OpenAPI 3.0 & Swagger UI (#9):** Integrated `drf-spectacular==0.30.0` with annotated request/response schemas and preset examples, exposing `/api/schema/`, `/api/docs/` (Swagger UI), and `/api/redoc/` (ReDoc).

## [1.1.0] - 2026-12-10

### Added
- **Docker & Docker Compose Support (#8):** Added `Dockerfile` (Python 3.13-slim, non-root `appuser`, Gunicorn 25.3, built-in healthcheck), `.dockerignore`, `docker-entrypoint.sh` (auto-runs migrations and seeds offline US places & OPIS fuel prices on first boot), `docker-compose.yml` with persistent `spotter_sqlite` volume, `DJANGO_DB_PATH` support in `settings.py`, and one-command Docker quickstart in `README.md`.

## [1.0.0] - 2026-12-10

### Added
- **Project Scaffold (#1):** Django 6.1.4 + DRF 3.18.3 setup, `.env.example`, DRF `AnonRateThrottle`, GitHub issue/PR templates, and approved design spec (`docs/designs/spotter_fuel_route_api.md`).
- **Offline Data Ingestion (#2):** `Place`, `Station`, `RouteCache`, and `GeocodeCache` ORM models; `load_us_places` (31,331 contiguous US + DC Census Gazetteer places) and `load_fuel_prices` (cleaning whitespace/mojibake, excluding 620 Canadian rows, deduplicating 6,626 unique US stations, 94.2% offline coordinate match rate).
- **Location Resolution & Routing (#3):** Local `"City, ST"` and `"lat,lon"` resolution (0 external calls), contiguous-US + DC ray-casting polygon validation, OpenRouteService Directions V2 (`https://api.heigit.org/openrouteservice`) with OSRM fallback, persistent SQLite `RouteCache`, and 60-second ORS failure cooldown.
- **Corridor Filter & Fuel Planner (#4):** Pure-Python geometry helpers, in-memory `1° × 1°` spatial grid index, segment-indexed corridor filter (~59 ms over 19,456 polyline points), and pure-Python cost-optimal greedy fuel planner (`fuel_planner.py`) verified against an exact DP oracle.
- **REST API & Interactive Map (#5):** `POST`/`GET /api/v1/route-plan/`, `GET /api/v1/route-plan/map/` (XSS-safe Leaflet 1.9.4 + OSM map), and `GET /api/v1/health/`.
- **Automated Tests (#6):** 27 unit and mocked DRF API tests covering CSV cleaning, geometry, corridor filtering, 100-trial exact DP equivalence, baseline comparison, caching, cooldown failover, and error codes (`400`/`422`/`502`/`503`).
- **Documentation & Demo Assets (#7):** `< 5 min` `README.md`, 9-request Postman collection (`postman/Spotter_Fuel_Route.postman_collection.json`), and step-by-step `DEVELOPMENT_LOG.md` with system-design talking points.
