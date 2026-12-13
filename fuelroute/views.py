"""DRF views for JSON route planning, interactive Leaflet map rendering, and health checks."""

from __future__ import annotations

from urllib.parse import urlencode

from django.conf import settings
from django.urls import reverse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.renderers import JSONRenderer, TemplateHTMLRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from fuelroute.models import Place, Station
from fuelroute.serializers import (
    ErrorResponseSerializer,
    HealthResponseSerializer,
    RoutePlanRequestSerializer,
    RoutePlanResponseSerializer,
)
from fuelroute.services.exceptions import FuelRouteError
from fuelroute.services.planner import build_route_plan

_ROUTE_PLAN_QUERY_PARAMS = [
    OpenApiParameter(
        name="start",
        type=OpenApiTypes.STR,
        location=OpenApiParameter.QUERY,
        required=True,
        description="Start location inside the contiguous USA (e.g. 'Chicago, IL' or '41.8370,-87.6849').",
        examples=[
            OpenApiExample("Short trip (Dallas)", value="Dallas, TX"),
            OpenApiExample("Medium trip (Chicago)", value="Chicago, IL"),
            OpenApiExample("Cross-country (New York)", value="New York, NY"),
        ],
    ),
    OpenApiParameter(
        name="finish",
        type=OpenApiTypes.STR,
        location=OpenApiParameter.QUERY,
        required=True,
        description="Finish location inside the contiguous USA (e.g. 'Denver, CO' or 'Los Angeles, CA').",
        examples=[
            OpenApiExample("Short trip (Houston)", value="Houston, TX"),
            OpenApiExample("Medium trip (Denver)", value="Denver, CO"),
            OpenApiExample("Cross-country (Los Angeles)", value="Los Angeles, CA"),
        ],
    ),
]

_ROUTE_PLAN_ERROR_RESPONSES = {
    400: OpenApiResponse(
        response=ErrorResponseSerializer,
        description="Invalid input, location not found, or coordinates outside the contiguous USA.",
    ),
    422: OpenApiResponse(
        response=ErrorResponseSerializer,
        description="No drivable route or no feasible fuel plan within the 500-mile range.",
    ),
    502: OpenApiResponse(
        response=ErrorResponseSerializer,
        description="Upstream routing provider returned a network or payload error.",
    ),
    503: OpenApiResponse(
        response=ErrorResponseSerializer,
        description="Routing providers unavailable or rate-limited.",
    ),
}


class RoutePlanView(APIView):
    """Compute a fuel-optimized US driving route via POST (JSON) or GET (query params)."""

    @extend_schema(
        tags=["Route Planning"],
        summary="Plan fuel-optimized US driving route (POST)",
        description=(
            "Resolves `start` and `finish` within the contiguous USA, fetches a driving route "
            "using at most one external routing API call (zero on cache hit), and selects "
            "cost-optimal fuel stops respecting a 500-mile max tank range at 10 MPG."
        ),
        request=RoutePlanRequestSerializer,
        examples=[
            OpenApiExample(
                "Cross-country (New York -> Los Angeles)",
                value={"start": "New York, NY", "finish": "Los Angeles, CA"},
                request_only=True,
            ),
            OpenApiExample(
                "Medium trip (Chicago -> Denver)",
                value={"start": "Chicago, IL", "finish": "Denver, CO"},
                request_only=True,
            ),
            OpenApiExample(
                "Short trip <= 500 mi (Dallas -> Houston)",
                value={"start": "Dallas, TX", "finish": "Houston, TX"},
                request_only=True,
            ),
        ],
        responses={
            200: OpenApiResponse(
                response=RoutePlanResponseSerializer,
                description="Fuel-optimized route, GeoJSON geometry, itemized stops, and map URL.",
            ),
            **_ROUTE_PLAN_ERROR_RESPONSES,
        },
    )
    def post(self, request: Request) -> Response:
        return self._handle_plan_request(request, request.data)

    @extend_schema(
        tags=["Route Planning"],
        summary="Plan fuel-optimized US driving route (GET)",
        description="Convenience GET variant accepting `start` and `finish` query parameters.",
        parameters=_ROUTE_PLAN_QUERY_PARAMS,
        responses={
            200: OpenApiResponse(
                response=RoutePlanResponseSerializer,
                description="Fuel-optimized route, GeoJSON geometry, itemized stops, and map URL.",
            ),
            **_ROUTE_PLAN_ERROR_RESPONSES,
        },
    )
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

    @extend_schema(
        tags=["Map"],
        summary="Render interactive Leaflet route map",
        description=(
            "Returns an HTML Leaflet map plotting the route polyline, start/finish pins, and "
            "numbered fuel stops with popups. Reuses the SQLite route cache (0 external calls "
            "when called after `/api/v1/route-plan/`)."
        ),
        parameters=_ROUTE_PLAN_QUERY_PARAMS,
        responses={
            (200, "text/html"): OpenApiResponse(
                response=OpenApiTypes.STR,
                description="Interactive Leaflet HTML page.",
            ),
            400: _ROUTE_PLAN_ERROR_RESPONSES[400],
            422: _ROUTE_PLAN_ERROR_RESPONSES[422],
        },
    )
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

    @extend_schema(
        tags=["Operations"],
        summary="Health and dataset readiness check",
        description="Returns loaded station/place counts and active routing provider configuration.",
        responses={200: HealthResponseSerializer},
    )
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
