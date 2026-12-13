"""DRF request and OpenAPI response serializers for the fuel route API."""

from rest_framework import serializers


class RoutePlanRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        required=True,
        allow_blank=False,
        max_length=200,
        trim_whitespace=True,
        help_text="Start location inside the contiguous USA (e.g. 'New York, NY' or '40.7128,-74.0060').",
    )
    finish = serializers.CharField(
        required=True,
        allow_blank=False,
        max_length=200,
        trim_whitespace=True,
        help_text="Finish location inside the contiguous USA (e.g. 'Los Angeles, CA').",
    )


class ResolvedLocationSerializer(serializers.Serializer):
    input = serializers.CharField()
    resolved = serializers.CharField()
    lat = serializers.FloatField()
    lon = serializers.FloatField()
    source = serializers.CharField()


class RouteGeometrySerializer(serializers.Serializer):
    type = serializers.CharField(default="LineString")
    coordinates = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField(), min_length=2, max_length=2)
    )


class RouteInfoSerializer(serializers.Serializer):
    distance_miles = serializers.FloatField()
    duration_hours = serializers.FloatField()
    geometry = RouteGeometrySerializer()


class VehicleConfigSerializer(serializers.Serializer):
    max_range_miles = serializers.FloatField()
    mpg = serializers.FloatField()
    start_fuel = serializers.CharField()


class FuelStopSerializer(serializers.Serializer):
    stop_number = serializers.IntegerField()
    opis_id = serializers.IntegerField()
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    lat = serializers.FloatField()
    lon = serializers.FloatField()
    mile_marker = serializers.FloatField()
    distance_from_route_miles = serializers.FloatField()
    price_per_gallon_usd = serializers.FloatField()
    gallons_purchased = serializers.FloatField()
    cost_usd = serializers.FloatField()


class RouteSummarySerializer(serializers.Serializer):
    number_of_stops = serializers.IntegerField()
    total_gallons_purchased = serializers.FloatField()
    fuel_consumed_gallons = serializers.FloatField()
    total_fuel_cost_usd = serializers.FloatField()


class RouteMetaSerializer(serializers.Serializer):
    routing_provider = serializers.CharField()
    external_api_calls = serializers.IntegerField()
    cached = serializers.BooleanField()
    processing_ms = serializers.FloatField()
    assumptions = serializers.ListField(child=serializers.CharField())


class RoutePlanResponseSerializer(serializers.Serializer):
    start = ResolvedLocationSerializer()
    finish = ResolvedLocationSerializer()
    route = RouteInfoSerializer()
    vehicle = VehicleConfigSerializer()
    fuel_stops = FuelStopSerializer(many=True)
    summary = RouteSummarySerializer()
    map_url = serializers.URLField()
    meta = RouteMetaSerializer()


class ErrorResponseSerializer(serializers.Serializer):
    error = serializers.CharField()
    message = serializers.CharField()
    field = serializers.CharField(required=False)
    details = serializers.DictField(required=False)


class HealthResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    stations_total = serializers.IntegerField()
    stations_geocoded = serializers.IntegerField()
    places_total = serializers.IntegerField()
    routing_provider = serializers.CharField()
    ors_configured = serializers.BooleanField()
    fallback_osrm_enabled = serializers.BooleanField()
