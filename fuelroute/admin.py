"""Django admin registrations for fuelroute models."""

from django.contrib import admin

from fuelroute.models import GeocodeCache, Place, RouteCache, Station


@admin.register(Place)
class PlaceAdmin(admin.ModelAdmin):
    list_display = ("display_name", "state", "latitude", "longitude")
    list_filter = ("state",)
    search_fields = ("name", "display_name")


@admin.register(Station)
class StationAdmin(admin.ModelAdmin):
    list_display = (
        "opis_id",
        "name",
        "city",
        "state",
        "price",
        "price_row_count",
        "geocode_source",
    )
    list_filter = ("state", "geocode_source")
    search_fields = ("opis_id", "name", "city", "address")


@admin.register(RouteCache)
class RouteCacheAdmin(admin.ModelAdmin):
    list_display = ("cache_key", "provider", "distance_miles", "duration_hours", "expires_at")
    list_filter = ("provider",)


@admin.register(GeocodeCache)
class GeocodeCacheAdmin(admin.ModelAdmin):
    list_display = ("query_key", "resolved_label", "provider", "expires_at")
    list_filter = ("provider",)
