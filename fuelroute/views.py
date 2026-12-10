"""DRF views for JSON route planning, interactive Leaflet map rendering, and health checks."""

from __future__ import annotations

from urllib.parse import urlencode

from django.conf import settings
from django.urls import reverse
from rest_framework import status
from rest_framework.renderers import JSONRenderer, TemplateHTMLRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from fuelroute.models import Place, Station
from fuelroute.serializers import RoutePlanRequestSerializer
from fuelroute.services.exceptions import FuelRouteError
from fuelroute.services.planner import build_route_plan


class RoutePlanView(APIView):
    """Compute a fuel-optimized US driving route via POST (JSON) or GET (query params)."""

    def post(self, request: Request) -> Response:
        return self._handle_plan_request(request, request.data)

    def get(self, request: Request) -> Response:
        return self._handle_plan_request(request, request.query_params)

    def _handle_plan_request(self, request: Request, raw_data) -> Response:
        serializer = RoutePlanRequestSerializer(data=raw_data)
        if not serializer.is_valid():
            return Response(
                {
                    "error": "invalid_input",
                    "message": "Both 'start' and 'finish' must be non-empty US locations.",
                    "details": serializer.errors,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        start_input = serializer.validated_data["start"]
        finish_input = serializer.validated_data["finish"]

        try:
            payload = build_route_plan(start_input, finish_input)
        except FuelRouteError as exc:
            return Response(exc.to_payload(), status=exc.http_status)

        map_path = reverse("fuelroute:route-plan-map")
        query_string = urlencode({"start": start_input, "finish": finish_input})
        payload["map_url"] = request.build_absolute_uri(f"{map_path}?{query_string}")
        return Response(payload, status=status.HTTP_200_OK)


class RouteMapView(APIView):
    """Render an interactive Leaflet map for a route plan (reusing cached routes)."""

    renderer_classes = [TemplateHTMLRenderer, JSONRenderer]
    template_name = "fuelroute/map.html"

    def get(self, request: Request) -> Response:
        serializer = RoutePlanRequestSerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(
                {
                    "error": "invalid_input",
                    "message": "Provide 'start' and 'finish' query parameters (e.g. ?start=Dallas, TX&finish=Houston, TX).",
                    "details": serializer.errors,
                    "route_data": None,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        start_input = serializer.validated_data["start"]
        finish_input = serializer.validated_data["finish"]

        try:
            payload = build_route_plan(start_input, finish_input)
        except FuelRouteError as exc:
            return Response(
                {
                    "error": exc.error_code,
                    "message": exc.message,
                    "details": exc.details,
                    "route_data": None,
                },
                status=exc.http_status,
            )

        return Response(
            {
                "route_data": payload,
                "error": None,
                "message": None,
            },
            status=status.HTTP_200_OK,
        )


class HealthView(APIView):
    """Lightweight operational readiness check reporting DB counts and active routing provider."""

    throttle_classes: list = []

    def get(self, request: Request) -> Response:
        cfg = settings.FUEL_ROUTE_CONFIG
        stations_total = Station.objects.count()
        stations_geocoded = Station.objects.filter(
            latitude__isnull=False, longitude__isnull=False
        ).count()
        places_total = Place.objects.count()

        return Response(
            {
                "status": "ok",
                "stations_total": stations_total,
                "stations_geocoded": stations_geocoded,
                "places_total": places_total,
                "routing_provider": cfg["ROUTING_PROVIDER"],
                "ors_configured": bool(cfg.get("ORS_API_KEY")),
                "fallback_osrm_enabled": bool(cfg.get("ROUTING_FALLBACK_OSRM")),
            },
            status=status.HTTP_200_OK,
        )
