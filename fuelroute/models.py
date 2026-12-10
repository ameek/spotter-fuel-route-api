"""Database models for US places, OPIS fuel stations, and persistent API caches."""

from django.db import models


class Place(models.Model):
    """Offline US Census Gazetteer place centroids for zero-call geocoding."""

    name = models.CharField(max_length=150)
    display_name = models.CharField(max_length=150)
    state = models.CharField(max_length=2)
    latitude = models.FloatField()
    longitude = models.FloatField()

    class Meta:
        unique_together = [("name", "state")]
        indexes = [
            models.Index(fields=["state", "name"], name="place_state_name_idx"),
        ]
        ordering = ["state", "name"]

    def __str__(self) -> str:
        return f"{self.display_name}, {self.state}"


class Station(models.Model):
    """Deduplicated retail fuel station loaded from the OPIS CSV dataset."""

    opis_id = models.IntegerField(unique=True)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=300)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2, db_index=True)
    rack_id = models.IntegerField(null=True, blank=True)

    price = models.DecimalField(max_digits=8, decimal_places=5)
    price_min = models.DecimalField(max_digits=8, decimal_places=5)
    price_median = models.DecimalField(max_digits=8, decimal_places=5)
    price_max = models.DecimalField(max_digits=8, decimal_places=5)
    price_row_count = models.PositiveSmallIntegerField(default=1)

    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geocode_source = models.CharField(max_length=30, blank=True)

    class Meta:
        ordering = ["opis_id"]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) - ${self.price}"


class RouteCache(models.Model):
    """Persistent SQLite cache for external routing API responses."""

    cache_key = models.CharField(max_length=255, unique=True)
    provider = models.CharField(max_length=32)
    distance_miles = models.FloatField()
    duration_hours = models.FloatField()
    coordinates_json = models.TextField()
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.cache_key} ({self.provider}, {self.distance_miles:.1f} mi)"


class GeocodeCache(models.Model):
    """Persistent SQLite cache for fallback external geocoding responses."""

    query_key = models.CharField(max_length=255, unique=True)
    resolved_label = models.CharField(max_length=255)
    latitude = models.FloatField()
    longitude = models.FloatField()
    provider = models.CharField(max_length=32)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.query_key} -> {self.resolved_label}"
