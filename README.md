# Spotter Fuel-Optimized Route API

A Django 6.1 + Django REST Framework API that plans US driving routes and selects the **cost-optimal sequence of fuel stops** for a vehicle with a **500-mile maximum range** and **10 MPG** fuel economy using the supplied OPIS truckstop retail fuel price dataset. Each response returns route GeoJSON, itemized fuel stops, total USD fuel spend, and a link to an interactive Leaflet map—using **at most one external routing API call** per uncached route and **zero** on cached repeats.

---

## Quick Start (< 5 Minutes)

### Option A: Docker Compose (Recommended — One Command)
Requires Docker + Docker Compose. Migrations, offline US Census places (31,331 rows), and OPIS fuel prices (6,626 US stations) bootstrap automatically on first start and persist in a named volume.

```bash
git clone https://github.com/ameek/spotter-fuel-route-api.git
cd spotter-fuel-route-api

# Optional: copy .env.example to .env and add ORS_API_KEY (free key from https://account.heigit.org/).
# If omitted or left empty, the API automatically falls back to public FOSSGIS OSRM (no key needed).
cp .env.example .env

docker compose up --build
```
The API is served via Gunicorn at **`http://localhost:8000`** (`GET /api/v1/health/`). To run tests inside Docker:
```bash
docker compose run --rm --entrypoint "" api python manage.py test -v 2
```

### Option B: Local Python Virtual Environment
Requires Python 3.12+ (tested on Python 3.14.3).

```bash
git clone https://github.com/ameek/spotter-fuel-route-api.git
cd spotter-fuel-route-api

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Optional: set ORS_API_KEY in .env (or leave empty to use public FOSSGIS OSRM fallback).

python manage.py migrate
python manage.py load_us_places
python manage.py load_fuel_prices data/fuel-prices-for-be-assessment.csv
python manage.py runserver
```

> `data/us_places_gazetteer.csv` (2025 US Census Bureau Gazetteer National Places, contiguous US + DC) is bundled so setup works completely offline. Pass `python manage.py load_us_places --download` if you want to re-fetch directly from `census.gov`.

---

## API Reference

Interactive API docs & OpenAPI schema are available once the server is running:
- **Swagger UI:** [`http://localhost:8000/api/docs/`](http://localhost:8000/api/docs/)
- **ReDoc:** [`http://localhost:8000/api/redoc/`](http://localhost:8000/api/redoc/)
- **OpenAPI 3.0 Schema:** [`http://localhost:8000/api/schema/`](http://localhost:8000/api/schema/)

Or import [`postman/Spotter_Fuel_Route.postman_collection.json`](postman/Spotter_Fuel_Route.postman_collection.json) into Postman (uses `{{base_url}}`, defaulting to `http://localhost:8000`).

### 1. Plan Route & Fuel Stops
- **`POST /api/v1/route-plan/`** (JSON body)
- **`GET /api/v1/route-plan/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA`** (convenience query params)

**Request body:**
```json
{
  "start": "New York, NY",
  "finish": "Los Angeles, CA"
}
```
Inputs accept `"City, ST"`, `"City, State"`, `"lat,lon"`, or street addresses (via optional cached external geocoder fallback).

**Example 200 response (abbreviated):**
```json
{
  "start": {
    "input": "New York, NY",
    "resolved": "New York, NY",
    "lat": 40.662712,
    "lon": -73.938728,
    "source": "local_places"
  },
  "finish": {
    "input": "Los Angeles, CA",
    "resolved": "Los Angeles, CA",
    "lat": 34.019394,
    "lon": -118.410825,
    "source": "local_places"
  },
  "route": {
    "distance_miles": 2809.08,
    "duration_hours": 45.21,
    "geometry": {
      "type": "LineString",
      "coordinates": [[-73.9387, 40.6627], "..."]
    }
  },
  "vehicle": {
    "max_range_miles": 500.0,
    "mpg": 10.0,
    "start_fuel": "full"
  },
  "fuel_stops": [
    {
      "stop_number": 1,
      "opis_id": 65787,
      "name": "SHEETZ #774",
      "address": "I-70, EXIT 169",
      "city": "New Concord",
      "state": "OH",
      "lat": 39.994932,
      "lon": -81.737615,
      "mile_marker": 486.78,
      "distance_from_route_miles": 0.91,
      "price_per_gallon_usd": 3.059,
      "gallons_purchased": 8.07,
      "cost_usd": 24.69
    }
  ],
  "summary": {
    "number_of_stops": 10,
    "total_gallons_purchased": 230.907,
    "fuel_consumed_gallons": 280.908,
    "total_fuel_cost_usd": 681.58
  },
  "map_url": "http://localhost:8000/api/v1/route-plan/map/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA",
  "meta": {
    "routing_provider": "openrouteservice",
    "external_api_calls": 1,
    "cached": false,
    "processing_ms": 1402.89,
    "assumptions": [
      "Vehicle starts with a full tank (500 miles / 50 gallons at 10 MPG) that is not charged.",
      "..."
    ]
  }
}
```

### 2. Interactive Leaflet Map
- **`GET /api/v1/route-plan/map/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA`**
- Renders the route polyline, green start pin, red finish pin, numbered fuel-stop markers with station popups, and a sidebar summary panel. Reuses the SQLite `RouteCache`, making **0 external API calls** when opened after a `route-plan/` request.

### 3. Health Check
- **`GET /api/v1/health/`**
- Returns loaded station/place counts and active routing provider status (`200 OK`).

### Error Responses
| HTTP | Error Code | Meaning |
|---|---|---|
| `400` | `invalid_input` | Missing, blank, or overly long `start`/`finish` |
| `400` | `location_not_found` | Input could not be resolved to coordinates |
| `400` | `outside_usa` | Input is outside the 48 contiguous US states and Washington, DC (e.g. `"Toronto, ON"`) |
| `422` | `no_feasible_fuel_plan` | Route has a >500-mile gap with no station within `CORRIDOR_MILES` (returns uncovered mile interval) |
| `422` | `route_not_found` | Routing provider could not find a drivable route between coordinates |
| `502` | `routing_provider_error` | Upstream provider returned a network error or malformed payload |
| `503` | `routing_provider_unavailable` | Upstream provider timed out, rate-limited (`429`), or failed after fallback |

---

## Architecture & Approach

```text
Client (Postman / Browser)
   ├─ POST/GET /api/v1/route-plan/ ──► RoutePlanView (DRF Throttle + Serializer)
   ├─ GET /api/v1/route-plan/map/  ──► RouteMapView  (DRF Throttle + Leaflet HTML)
   │                                         │
   │                                         ▼ (shared build_route_plan)
   │                                   LocationResolver  (local Place table -> US polygon check)
   │                                         ▼
   │                                   RouteService      (SQLite RouteCache -> ORS -> OSRM fallback)
   │                                         ▼
   │                                   CorridorFilter    (1° spatial grid over 6,245 geocoded stations)
   │                                         ▼
   │                                   FuelPlanner       (pure-Python optimal greedy solver)
   └─ GET /api/v1/health/ ───────────► HealthView
```

### Data Cleaning & Offline Geocoding
- `data/fuel-prices-for-be-assessment.csv` has **8,151** rows with trailing whitespace, **1** mojibake station name (`Stuckeyâ€™s` -> `Stuckey's`), **620** Canadian rows, **905** duplicate US OPIS ID rows, and **zero lat/lon coordinates**.
- `load_us_places` loads **31,331** contiguous US + DC places from the 2025 US Census Gazetteer (resolving 209 base-name collisions deterministically with `city > town > village > borough > CDP` priority).
- `load_fuel_prices` strips whitespace, fixes mojibake, skips Canadian rows, aggregates duplicate OPIS IDs into `price_min`, `price_median`, `price_max`, and `price_row_count`, and attaches offline city centroids—matching **6,245 / 6,626 unique US stations (94.2%)** with zero external API calls.

### Single-Call Routing & Failover
- Standard `"City, ST"` and `"lat,lon"` inputs resolve locally (`0` external calls), leaving **1 external Directions call** to OpenRouteService (`https://api.heigit.org/openrouteservice`, migrated from the deprecated `api.openrouteservice.org`).
- Routes are persisted in SQLite `RouteCache` keyed by 4-decimal-place rounded coordinates (~11 m), so repeated API calls and the Leaflet map page make **0 external calls**.
- If ORS fails or rate-limits (`429`/5xx/timeout), a 60-second cooldown activates and requests automatically fail over to public FOSSGIS OSRM (`1` call during cooldown).

### Cost-Optimal Fuel-Stop Algorithm (`fuelroute/services/fuel_planner.py`)
- Pure Python with zero Django imports, solving the fixed-path continuous partial-fill refuelling problem:
  1. Model a full starting tank as virtual mile `0` with price `$0` and 500 miles of fuel, and finish as virtual price `$0`.
  2. At each stop, look ahead up to `500` miles:
     - If a **strictly cheaper** station (or finish) is within range, buy only enough fuel to reach the **earliest** strictly cheaper node.
     - Else if an **equal-price** station is within range, buy only enough to reach the **farthest** equal-price station (same optimal dollar cost, fewer redundant stops).
     - Else fill the tank completely to `500` miles (current station is cheapest within range) and advance to the **cheapest** reachable station ahead.
- Proven exact in `tests/test_fuel_planner.py` against a **100-trial exact dynamic-programming oracle** (0 mismatches) and verified to beat naive refuelling baselines.

---

## Assumptions (Configurable via `.env`)

| Setting | Default | Behavior |
|---|---|---|
| `START_FUEL_MODE` | `full` | Starts with a full 500-mile unbilled tank (`<= 500` mi trips need 0 stops and cost `$0.00`). Set `empty` to buy initial fuel within `START_EMPTY_RADIUS_MILES=10`. |
| `VEHICLE_RANGE_MILES` | `500` | Tank capacity in driving miles (`50` gallons at `10` MPG). |
| `VEHICLE_MPG` | `10` | Fuel consumption rate (`gallons = miles / 10`). |
| `CORRIDOR_MILES` | `5` | Straight-line distance from route polyline for eligible stations; detour miles are not added. |
| `PRICE_STRATEGY` | `min` | Price selected when an OPIS ID has multiple rows (`min`, `median`, or `mean`). |
| Ending fuel | `0` reserve | No reserve required at finish; leftover fuel is not refunded. |
| Geographic scope | Contiguous US + DC | 620 Canadian rows excluded; border verified via contiguous-US ray-casting polygon. |

---

## Measured Performance

Measured locally on Python 3.14 + SQLite with 6,245 geocoded stations loaded:

| Route | Distance | Polyline Vertices | Stops | Total Fuel Cost | External Calls (Uncached / Cached) | Cached Latency |
|---|---:|---:|---:|---:|---:|---:|
| Dallas, TX -> Houston, TX | 238.7 mi | 1,450 | 0 | $0.00 | 1 / 0 | 2.6 ms |
| Chicago, IL -> Denver, CO | 1,000.7 mi | ~6,500 | 2 | $145.33 | 1 / 0 | ~49 ms |
| New York, NY -> Los Angeles, CA | 2,809.1 mi | 19,456 | 10 | $681.58 | 1 / 0 | 64.8 ms |

Uncached latency is dominated by the external routing API (~1.3–1.9 s for cross-country GeoJSON); local corridor extraction takes ~48–60 ms and fuel optimization takes **< 0.5 ms**.

---

## Running Tests

```bash
python manage.py test -v 2
```
Runs 28 unit and mocked DRF API tests (`tests/test_csv_loader.py`, `tests/test_geometry_and_corridor.py`, `tests/test_fuel_planner.py`, `tests/test_api.py`) in ~0.11 s with zero network calls.

---

## Limitations & Future Improvements
1. **City-centroid station coordinates:** Matching against Census Places yields 94.2% offline coverage, but rural interstate exits can sit a few miles from town centroids, and 381 stations in unincorporated junctions remain unmatched. Next step: enrich `I-xx, EXIT n` rows offline using OpenStreetMap `highway=motorway_junction` nodes.
2. **Detour miles ignored:** Adding straight-line or road-network detour penalties would refine station selection when two stops have near-identical prices.
3. **Production scaling:** Replace SQLite caches with Redis, move station spatial queries to PostgreSQL + PostGIS (`ST_DWithin`), and add background precomputation for high-traffic corridors.

---

## Attribution
- Map data and tiles: **© OpenStreetMap contributors**
- Driving directions & Pelias geocoding: **openrouteservice by HeiGIT** (`https://heigit.org/`)
- Fallback routing: **FOSSGIS OSRM** (`https://routing.openstreetmap.de/`)
- Offline US place centroids: **US Census Bureau Gazetteer Places (2025, public domain)**
