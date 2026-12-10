"""URL routes for the fuelroute API and map views."""

from django.urls import path

from fuelroute.views import HealthView, RouteMapView, RoutePlanView

app_name = "fuelroute"

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("route-plan/", RoutePlanView.as_view(), name="route-plan"),
    path("route-plan/map/", RouteMapView.as_view(), name="route-plan-map"),
]
