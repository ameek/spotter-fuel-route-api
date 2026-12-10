"""Domain exceptions mapped cleanly to HTTP error responses in API views."""

from __future__ import annotations


class FuelRouteError(Exception):
    """Base domain exception carrying a stable machine-readable error code and HTTP status."""

    http_status: int = 400
    error_code: str = "fuel_route_error"

    def __init__(self, message: str, *, field: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.field = field
        self.details = details or {}

    def to_payload(self) -> dict:
        payload: dict = {
            "error": self.error_code,
            "message": self.message,
        }
        if self.field:
            payload["field"] = self.field
        if self.details:
            payload["details"] = self.details
        return payload


class LocationNotFoundError(FuelRouteError):
    http_status = 400
    error_code = "location_not_found"


class OutsideUSAError(FuelRouteError):
    http_status = 400
    error_code = "outside_usa"


class RouteNotFoundError(FuelRouteError):
    http_status = 422
    error_code = "route_not_found"


class InfeasibleRouteError(FuelRouteError):
    http_status = 422
    error_code = "no_feasible_fuel_plan"

    def __init__(
        self,
        message: str,
        *,
        gap_start_mile: float,
        gap_end_mile: float,
        corridor_miles: float | None = None,
    ):
        details: dict = {
            "gap_start_mile": round(gap_start_mile, 2),
            "gap_end_mile": round(gap_end_mile, 2),
        }
        if corridor_miles is not None:
            details["corridor_miles"] = corridor_miles
        super().__init__(message, details=details)
        self.gap_start_mile = gap_start_mile
        self.gap_end_mile = gap_end_mile


class RoutingProviderError(FuelRouteError):
    http_status = 502
    error_code = "routing_provider_error"


class RoutingProviderUnavailableError(FuelRouteError):
    http_status = 503
    error_code = "routing_provider_unavailable"
