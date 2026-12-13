"""Django settings for spotter_fuel project."""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


DEBUG = _env_bool("DJANGO_DEBUG", True)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or (
    "django-insecure-local-dev-only-set-DJANGO_SECRET_KEY-in-env"
)

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "fuelroute",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "spotter_fuel.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "spotter_fuel.wsgi.application"

_db_path = Path(os.environ.get("DJANGO_DB_PATH", str(BASE_DIR / "db.sqlite3")))
_db_path.parent.mkdir(parents=True, exist_ok=True)

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _db_path,
    }
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "spotter-fuel-runtime-cache",
        "OPTIONS": {
            "MAX_ENTRIES": 2000,
        },
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.console.EmailBackend",
    },
}

API_THROTTLE_RATE = os.environ.get("API_THROTTLE_RATE", "60/min").strip() or "60/min"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": API_THROTTLE_RATE,
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Spotter Fuel-Optimized Route API",
    "DESCRIPTION": (
        "Computes US driving routes (500-mile max range, 10 MPG) and cost-optimal fuel stops "
        "from offline-geocoded OPIS truckstop prices using at most one external routing call per "
        "uncached route and zero on cached repeats."
    ),
    "VERSION": "1.2.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SWAGGER_UI_SETTINGS": {
        "deepLinking": True,
        "displayRequestDuration": True,
    },
}

FUEL_ROUTE_CONFIG = {
    "ROUTING_PROVIDER": os.environ.get("ROUTING_PROVIDER", "ors").strip().lower() or "ors",
    "ROUTING_FALLBACK_OSRM": _env_bool("ROUTING_FALLBACK_OSRM", True),
    "ORS_API_KEY": os.environ.get("ORS_API_KEY", "").strip(),
    "ORS_BASE_URL": (
        os.environ.get("ORS_BASE_URL", "https://api.heigit.org/openrouteservice")
        .strip()
        .rstrip("/")
    ),
    "ORS_GEOCODE_URL": (
        os.environ.get("ORS_GEOCODE_URL", "https://api.heigit.org/pelias/v1/search")
        .strip()
        .rstrip("/")
    ),
    "OSRM_BASE_URL": (
        os.environ.get("OSRM_BASE_URL", "https://routing.openstreetmap.de/routed-car")
        .strip()
        .rstrip("/")
    ),
    "GEOCODER_FALLBACK": os.environ.get("GEOCODER_FALLBACK", "ors").strip().lower() or "ors",
    "VEHICLE_RANGE_MILES": _env_float("VEHICLE_RANGE_MILES", 500.0),
    "VEHICLE_MPG": _env_float("VEHICLE_MPG", 10.0),
    "CORRIDOR_MILES": _env_float("CORRIDOR_MILES", 5.0),
    "START_FUEL_MODE": os.environ.get("START_FUEL_MODE", "full").strip().lower() or "full",
    "START_EMPTY_RADIUS_MILES": _env_float("START_EMPTY_RADIUS_MILES", 10.0),
    "PRICE_STRATEGY": os.environ.get("PRICE_STRATEGY", "min").strip().lower() or "min",
    "ROUTE_CACHE_TTL_SECONDS": _env_int("ROUTE_CACHE_TTL_SECONDS", 86400),
    "ROUTE_CACHE_MAX_ENTRIES": _env_int("ROUTE_CACHE_MAX_ENTRIES", 1000),
    "ORS_COOLDOWN_SECONDS": _env_int("ORS_COOLDOWN_SECONDS", 60),
    "HTTP_TIMEOUT_SECONDS": _env_float("HTTP_TIMEOUT_SECONDS", 8.0),
    "HTTP_USER_AGENT": "spotter-fuel-route-api/1.0 (https://github.com/ameek/spotter-fuel-route-api)",
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {
            "format": "[%(asctime)s] %(levelname)s %(name)s: %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
    },
    "loggers": {
        "fuelroute": {
            "handlers": ["console"],
            "level": "INFO",
        },
    },
}
