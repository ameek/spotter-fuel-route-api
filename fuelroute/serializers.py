"""DRF request serializers for the fuel route API."""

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
