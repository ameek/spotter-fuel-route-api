#!/bin/sh
set -eu

echo "[entrypoint] Applying Django migrations..."
python manage.py migrate --noinput

# Bootstrap offline US places and OPIS fuel prices automatically on first start.
NEED_PLACES=$(python -c "import os, django; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spotter_fuel.settings'); django.setup(); from fuelroute.models import Place; print(1 if Place.objects.count() == 0 else 0)")
if [ "$NEED_PLACES" = "1" ]; then
    echo "[entrypoint] Loading offline US Census Gazetteer places..."
    python manage.py load_us_places
fi

NEED_STATIONS=$(python -c "import os, django; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spotter_fuel.settings'); django.setup(); from fuelroute.models import Station; print(1 if Station.objects.count() == 0 else 0)")
if [ "$NEED_STATIONS" = "1" ]; then
    echo "[entrypoint] Loading and geocoding OPIS fuel prices..."
    python manage.py load_fuel_prices data/fuel-prices-for-be-assessment.csv
fi

echo "[entrypoint] Starting server..."
exec "$@"
