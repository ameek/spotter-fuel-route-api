"""DRF API and Leaflet map integration tests with mocked routing providers (zero network)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase

from fuelroute.models import Place, RouteCache, Station
from fuelroute.services.exceptions import (
    RoutingProviderError,
    RoutingProviderUnavailableError,
)
from fuelroute.services.routing import ORS_COOLDOWN_CACHE_KEY, RouteResult
from fuelroute.services.station_index import clear_station_index


def _config_override(**updates) -> dict:
    cfg = dict(settings.FUEL_ROUTE_CONFIG)
    cfg.update(updates)
    return cfg


class RoutePlanAPITests(APITestCase):
    def setUp(self) -> None:
        cache.clear()
        clear_station_index()
        RouteCache.objects.all().delete()

        # Seed local US places along a straight lat=35.0 corridor from lon -100 to -86 (~790 mi)
        # and a short segment from lon -100 to -98 (~113 mi).
        Place.objects.create(
            name="amarillo", display_name="Amarillo", state="TX", latitude=35.0, longitude=-100.0
        )
        Place.objects.create(
            name="elk city", display_name="Elk City", state="OK", latitude=35.0, longitude=-98.0
        )
        Place.objects.create(
            name="memphis", display_name="Memphis", state="TN", latitude=35.0, longitude=-86.0
        )

        # Seed corridor stations along lat=35.0 (prices chosen so Station 2002 is much cheaper)
        Station.objects.create(
            opis_id=2001,
            name="EXPENSIVE STOP",
            address="I-40 EXIT 10",
            city="Midwest",
            state="OK",
            price=Decimal("4.20000"),
            price_min=Decimal("4.20000"),
            price_median=Decimal("4.20000"),
            price_max=Decimal("4.20000"),
            latitude=35.01,
            longitude=-96.5,
            geocode_source="census_place",
        )
        Station.objects.create(
            opis_id=2002,
            name="BARGAIN <script>FUEL</script>",
            address="I-40 EXIT 50",
            city="Little Rock",
            state="AR",
            price=Decimal("2.85000"),
            price_min=Decimal("2.85000"),
            price_median=Decimal("2.85000"),
            price_max=Decimal("2.85000"),
            latitude=35.01,
            longitude=-92.5,
            geocode_source="census_place",
        )
        Station.objects.create(
            opis_id=2003,
            name="HIGHWAY PLAZA",
            address="I-40 EXIT 90",
            city="West Memphis",
            state="AR",
            price=Decimal("3.45000"),
            price_min=Decimal("3.45000"),
            price_median=Decimal("3.45000"),
            price_max=Decimal("3.45000"),
            latitude=35.01,
            longitude=-89.0,
            geocode_source="census_place",
        )

    def tearDown(self) -> None:
        cache.clear()
        clear_station_index()

    def test_health_endpoint_reports_counts(self) -> None:
        resp = self.client.get("/api/v1/health/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["stations_total"], 3)
        self.assertEqual(data["stations_geocoded"], 3)
        self.assertEqual(data["places_total"], 3)

    @override_settings(FUEL_ROUTE_CONFIG=_config_override(ORS_API_KEY="test-key", ROUTING_PROVIDER="ors"))
    @patch("fuelroute.services.routing.OpenRouteServiceProvider.get_route")
    def test_short_trip_returns_zero_stops_and_zero_cost(self, mock_ors) -> None:
        mock_ors.return_value = RouteResult(
            distance_miles=120.0,
            duration_hours=2.0,
            coordinates_lon_lat=[[-100.0, 35.0], [-99.0, 35.0], [-98.0, 35.0]],
            provider="openrouteservice",
            cached=False,
            external_calls=1,
        )

        resp = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Elk City, OK"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["summary"]["number_of_stops"], 0)
        self.assertEqual(body["summary"]["total_fuel_cost_usd"], 0.0)
        self.assertEqual(body["summary"]["fuel_consumed_gallons"], 12.0)
        self.assertEqual(body["meta"]["external_api_calls"], 1)
        self.assertFalse(body["meta"]["cached"])
        self.assertIn("map_url", body)
        self.assertTrue(any("$0.00" in note for note in body["meta"]["assumptions"]))

    @override_settings(FUEL_ROUTE_CONFIG=_config_override(ORS_API_KEY="test-key", ROUTING_PROVIDER="ors"))
    @patch("fuelroute.services.routing.OpenRouteServiceProvider.get_route")
    def test_long_trip_caches_across_post_get_and_map_with_single_external_call(self, mock_ors) -> None:
        mock_ors.return_value = RouteResult(
            distance_miles=800.0,
            duration_hours=12.5,
            coordinates_lon_lat=[[-100.0, 35.0], [-96.5, 35.0], [-92.5, 35.0], [-89.0, 35.0], [-86.0, 35.0]],
            provider="openrouteservice",
            cached=False,
            external_calls=1,
        )

        # 1. First POST makes 1 external routing call.
        resp1 = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Memphis, TN"},
            format="json",
        )
        self.assertEqual(resp1.status_code, 200)
        body1 = resp1.json()
        self.assertEqual(body1["meta"]["external_api_calls"], 1)
        self.assertFalse(body1["meta"]["cached"])
        self.assertGreaterEqual(body1["summary"]["number_of_stops"], 1)
        # Verify stop 2002 ($2.85) is chosen over expensive 2001 ($4.20)
        self.assertEqual([s["opis_id"] for s in body1["fuel_stops"]], [2002])
        self.assertAlmostEqual(body1["summary"]["total_gallons_purchased"], 30.0, places=2)
        self.assertAlmostEqual(body1["summary"]["total_fuel_cost_usd"], 85.5, places=2)
        self.assertEqual(body1["route"]["geometry"]["type"], "LineString")

        # 2. Convenience GET hits SQLite RouteCache -> 0 external calls.
        resp2 = self.client.get(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Memphis, TN"},
        )
        self.assertEqual(resp2.status_code, 200)
        body2 = resp2.json()
        self.assertEqual(body2["meta"]["external_api_calls"], 0)
        self.assertTrue(body2["meta"]["cached"])

        # 3. Map view hits the exact same cache -> 0 external calls and safely escapes <script>.
        map_resp = self.client.get(
            "/api/v1/route-plan/map/",
            {"start": "Amarillo, TX", "finish": "Memphis, TN"},
        )
        self.assertEqual(map_resp.status_code, 200)
        html = map_resp.content.decode("utf-8")
        self.assertIn("leaflet.js", html)
        self.assertIn("route-plan-data", html)
        self.assertNotIn("<script>FUEL</script>", html)

        # Exactly 1 external call across all 3 requests!
        self.assertEqual(mock_ors.call_count, 1)

    @override_settings(FUEL_ROUTE_CONFIG=_config_override(GEOCODER_FALLBACK="none"))
    def test_validation_errors_return_400(self) -> None:
        missing = self.client.post("/api/v1/route-plan/", {"start": "Amarillo, TX"}, format="json")
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.json()["error"], "invalid_input")

        canada = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Toronto, ON"},
            format="json",
        )
        self.assertEqual(canada.status_code, 400)
        self.assertEqual(canada.json()["error"], "outside_usa")
        self.assertEqual(canada.json()["field"], "finish")

        foreign_coords = self.client.post(
            "/api/v1/route-plan/",
            {"start": "43.6532,-79.3832", "finish": "Amarillo, TX"},
            format="json",
        )
        self.assertEqual(foreign_coords.status_code, 400)
        self.assertEqual(foreign_coords.json()["error"], "outside_usa")

        unknown = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Nonexistent Place, TX", "finish": "Amarillo, TX"},
            format="json",
        )
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(unknown.json()["error"], "location_not_found")

    @override_settings(FUEL_ROUTE_CONFIG=_config_override(ORS_API_KEY="test-key", ROUTING_PROVIDER="ors"))
    @patch("fuelroute.services.routing.OpenRouteServiceProvider.get_route")
    def test_infeasible_corridor_returns_422(self, mock_ors) -> None:
        Station.objects.all().delete()
        clear_station_index()
        mock_ors.return_value = RouteResult(
            distance_miles=800.0,
            duration_hours=12.0,
            coordinates_lon_lat=[[-100.0, 35.0], [-86.0, 35.0]],
            provider="openrouteservice",
            cached=False,
            external_calls=1,
        )

        resp = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Memphis, TN"},
            format="json",
        )
        self.assertEqual(resp.status_code, 422)
        body = resp.json()
        self.assertEqual(body["error"], "no_feasible_fuel_plan")
        self.assertEqual(body["details"]["gap_start_mile"], 0.0)
        self.assertEqual(body["details"]["gap_end_mile"], 800.0)

    @override_settings(
        FUEL_ROUTE_CONFIG=_config_override(
            ORS_API_KEY="test-key",
            ROUTING_PROVIDER="ors",
            ROUTING_FALLBACK_OSRM=True,
            ORS_COOLDOWN_SECONDS=60,
        )
    )
    @patch("fuelroute.services.routing.OSRMProvider.get_route")
    @patch("fuelroute.services.routing.OpenRouteServiceProvider.get_route")
    def test_ors_failure_falls_back_to_osrm_and_sets_cooldown(self, mock_ors, mock_osrm) -> None:
        mock_ors.side_effect = RoutingProviderUnavailableError("ORS 429")
        mock_osrm.return_value = RouteResult(
            distance_miles=120.0,
            duration_hours=2.0,
            coordinates_lon_lat=[[-100.0, 35.0], [-98.0, 35.0]],
            provider="osrm",
            cached=False,
            external_calls=1,
        )

        # First call attempts ORS (fails) then falls back to OSRM (2 total calls) and sets cooldown.
        r1 = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Elk City, OK"},
            format="json",
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["meta"]["routing_provider"], "osrm")
        self.assertEqual(r1.json()["meta"]["external_api_calls"], 2)
        self.assertTrue(cache.get(ORS_COOLDOWN_CACHE_KEY))

        # Second uncached route during cooldown skips ORS and goes directly to OSRM in 1 call!
        mock_osrm.return_value = RouteResult(
            distance_miles=800.0,
            duration_hours=12.0,
            coordinates_lon_lat=[[-100.0, 35.0], [-92.5, 35.0], [-86.0, 35.0]],
            provider="osrm",
            cached=False,
            external_calls=1,
        )
        r2 = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Memphis, TN"},
            format="json",
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["meta"]["routing_provider"], "osrm")
        self.assertEqual(r2.json()["meta"]["external_api_calls"], 1)
        self.assertEqual(mock_ors.call_count, 1)

    @override_settings(
        FUEL_ROUTE_CONFIG=_config_override(
            ORS_API_KEY="test-key",
            ROUTING_PROVIDER="ors",
            ROUTING_FALLBACK_OSRM=False,
        )
    )
    @patch("fuelroute.services.routing.OpenRouteServiceProvider.get_route")
    def test_provider_failures_return_clean_502_and_503(self, mock_ors) -> None:
        mock_ors.side_effect = RoutingProviderError("Malformed JSON")
        r502 = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Elk City, OK"},
            format="json",
        )
        self.assertEqual(r502.status_code, 502)
        self.assertEqual(r502.json()["error"], "routing_provider_error")

        cache.clear()
        mock_ors.side_effect = RoutingProviderUnavailableError("Timeout")
        r503 = self.client.post(
            "/api/v1/route-plan/",
            {"start": "Amarillo, TX", "finish": "Elk City, OK"},
            format="json",
        )
        self.assertEqual(r503.status_code, 503)
        self.assertEqual(r503.json()["error"], "routing_provider_unavailable")

    def test_openapi_schema_swagger_and_redoc_endpoints(self) -> None:
        schema_resp = self.client.get("/api/schema/?format=json")
        self.assertEqual(schema_resp.status_code, 200)
        schema = schema_resp.json()
        self.assertTrue(schema["openapi"].startswith("3.0"))
        self.assertIn("/api/v1/route-plan/", schema["paths"])
        self.assertIn("/api/v1/route-plan/map/", schema["paths"])
        self.assertIn("/api/v1/health/", schema["paths"])

        docs_resp = self.client.get("/api/docs/")
        self.assertEqual(docs_resp.status_code, 200)
        self.assertIn(b"swagger-ui", docs_resp.content.lower())

        redoc_resp = self.client.get("/api/redoc/")
        self.assertEqual(redoc_resp.status_code, 200)
        self.assertIn(b"redoc", redoc_resp.content.lower())
