"""Base settings shared by every environment.

All values that differ between machines or deployments are read from environment
variables (see ``.env.example``). Nothing secret is stored in this file.
"""

from pathlib import Path

import environ

# <repo root>/src/venue_ticketing/settings/base.py -> parents[3] is the repo root.
BASE_DIR = Path(__file__).resolve().parents[3]

env = environ.Env()
# Load a local .env file when present. Real environment variables always win.
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.postgres",
    "django.contrib.sessions",
    "django.contrib.messages",
    "rest_framework",
    "drf_spectacular",
    "venue_ticketing.core",
    "venue_ticketing.access",
    "venue_ticketing.accounts",
    "venue_ticketing.audit",
    "venue_ticketing.approvals",
    "venue_ticketing.venues",
    "venue_ticketing.catalog",
    "venue_ticketing.booking",
    "venue_ticketing.payments",
    "venue_ticketing.tickets",
    "venue_ticketing.reports",
    "venue_ticketing.central",
    "venue_ticketing.events",
    "venue_ticketing.observability",
    "venue_ticketing.health",
]

MIDDLEWARE = [
    "venue_ticketing.observability.middleware.RequestObservabilityMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

AUTH_USER_MODEL = "accounts.User"

# Origins allowed to send cookie-authenticated writes. Deployments serve the site and the API on
# one domain and need none; local development adds the frontend's address in dev.py.
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# The second sign-in step (authenticator code). Only local development turns this off.
SECOND_STEP_ENABLED = True

# Sign-in protection: too many wrong passwords lock the account for a while.
AUTH_MAX_FAILED_ATTEMPTS = 5
AUTH_LOCKOUT_MINUTES = 15
# Second sign-in step (one-time codes from an authenticator app).
TOTP_ENCRYPTION_KEY = env("TOTP_ENCRYPTION_KEY")  # Fernet key; see .env.example
SECOND_STEP_PENDING_SECONDS = 300  # time allowed between the password and the code
RECOVERY_CODE_COUNT = 8

# Approvals: how long a request waits, and how long an approval stays usable.
APPROVAL_PENDING_DAYS = 7
APPROVAL_VALID_HOURS = 24

# Where staff open the admin panel; used in invitation emails.
ADMIN_BASE_URL = env("ADMIN_BASE_URL", default="http://localhost:5173")

# Email. Development prints emails to the console; deployments set a real SMTP backend.
EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="no-reply@example.com")
# The mail server, used only by the SMTP backend. TLS (usually port 587) and SSL (usually 465)
# are two ways of encrypting the connection; turn on one of them, never both.
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_USE_SSL = env.bool("EMAIL_USE_SSL", default=False)
# A mail server that stops answering fails the send (and it is retried) instead of hanging.
EMAIL_TIMEOUT = 30
# A paid order still without its confirmation after this long is queued again.
CONFIRMATION_SWEEP_AFTER_MINUTES = 30

ROOT_URLCONF = "venue_ticketing.urls"
WSGI_APPLICATION = "venue_ticketing.wsgi.application"
ASGI_APPLICATION = "venue_ticketing.asgi.application"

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

# PostgreSQL only, in development too, so locking and constraints behave as in production.
DATABASES = {"default": env.db("DATABASE_URL")}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Redis is the Celery broker and the cache.
REDIS_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}
}

CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TASK_ALWAYS_EAGER = False
CELERY_TASK_TIME_LIMIT = 300

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    # Secure by default: an endpoint must say explicitly that it is public.
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_RATES": {
        "login": "10/min",
        "second_step": "10/min",
        "invitation": "10/min",
        "hold": "30/min",
        "email_link": "5/min",
        "browse": "300/min",
        "scanner_pair": "10/min",
    },
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Venue Ticketing System API",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# A staff session ends after 8 hours with no activity. Every request renews it, so someone who is
# working in the dashboard is never signed out in the middle of a task.
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# Times are stored in UTC. Each tenant's own time zone is applied when displaying.
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": "venue_ticketing.observability.context.RequestIdFilter"}},
    "formatters": {
        "json": {
            "()": "pythonjsonlogger.json.JsonFormatter",
            "format": "%(asctime)s %(levelname)s %(name)s %(request_id)s %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "filters": ["request_id"],
        }
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}

# Metrics endpoint: off unless a token is set. The tenant's collector sends this token.
METRICS_TOKEN = env("METRICS_TOKEN", default="")

# Deliver outbox events every few seconds (run with ``celery -A venue_ticketing beat``).
CELERY_BEAT_SCHEDULE = {
    "publish-outbox-events": {"task": "events.publish_pending", "schedule": 5.0},
}

# ---- Booking path ----
# Where buyers open the website; used in payment return addresses and emails.
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", default="http://localhost:5173")
# The payment provider. "fake" runs the whole flow with no outside service.
# The central admin: where this tenant sends signed event batches and heartbeats. Empty means
# this deployment reports nowhere (the tenant keeps working either way).
TENANT_ID = env("TENANT_ID", default="")
CENTRAL_ADMIN_URL = env("CENTRAL_ADMIN_URL", default="")
CENTRAL_ADMIN_SECRET = env("CENTRAL_ADMIN_SECRET", default="")
# The platform version this deployment runs, reported in every heartbeat.
PLATFORM_VERSION = env("PLATFORM_VERSION", default="0.1.0")
# True only in the central admin deployment, which then serves the /central endpoints.
CENTRAL_ADMIN_ENABLED = env.bool("CENTRAL_ADMIN_ENABLED", default=False)

# Where the 3D room models are kept: one folder per model, holding model.glb and seats.json.
# A folder added here can be registered on the Models page without changing any code.
ROOM_MODELS_DIR = Path(env("ROOM_MODELS_DIR", default=str(BASE_DIR / "room-models")))
# A signed request older than this is refused, so a captured one cannot be replayed later.
CENTRAL_SIGNATURE_MAX_AGE_SECONDS = 300
PAYMENT_PROVIDER = env("PAYMENT_PROVIDER", default="fake")
FAKE_PROVIDER_SECRET = env("FAKE_PROVIDER_SECRET", default="dev-only-fake-provider-secret")
MAX_PAYMENT_ATTEMPTS = 3
# A refund the provider keeps refusing goes to the staff queue after this many tries.
MAX_REFUND_ATTEMPTS = 3
# Emailed confirmation codes (cancel on the site, postponement refund).
ORDER_CODE_MINUTES = 15
ORDER_CODE_MAX_TRIES = 5
# How many orders one cancellation batch handles, and how many emails one sending batch handles.
CANCEL_BATCH_SIZE = 50
NOTICE_BATCH_SIZE = 100
# Keys that sign ticket QR codes: {key id: secret}. The first is used for new tickets; older
# ones stay valid for checking. Real deployments set TICKET_SIGNING_KEY in the environment.
TICKET_SIGNING_KEYS = {"k1": env("TICKET_SIGNING_KEY", default="dev-only-ticket-signing-key")}
GUEST_COOKIE_NAME = "vt_guest"
GUEST_COOKIE_DAYS = 30
LIST_COOKIE_NAME = "vt_list"
LIST_SESSION_MINUTES = 120
TICKET_LIST_LINK_MINUTES = 30
ORDER_LINK_DAYS_AFTER_EVENT = 30

CELERY_BEAT_SCHEDULE.update(
    {
        "expire-orders-and-holds": {"task": "booking.expire", "schedule": 60.0},
        "retry-refunds": {"task": "payments.retry_refunds", "schedule": 120.0},
        "send-events-to-central": {"task": "events.send_to_central", "schedule": 30.0},
        "check-tenants": {"task": "central.check_tenants", "schedule": 60.0},
        "send-heartbeat": {"task": "events.send_heartbeat", "schedule": 60.0},
        "expire-reservations": {"task": "booking.expire_reservations", "schedule": 300.0},
        "build-report-summaries": {"task": "reports.build_summaries", "schedule": 1800.0},
        "send-daily-report": {"task": "reports.send_daily_email", "schedule": 900.0},
        "resume-showing-jobs": {"task": "booking.resume_showing_jobs", "schedule": 180.0},
        "resend-missing-confirmations": {
            "task": "booking.send_missing_confirmations",
            "schedule": 300.0,
        },
    }
)
