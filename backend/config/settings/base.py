"""Settings shared by every environment.

Values come from environment variables, falling back to the repo-root ``.env`` file.
Apps must read their settings from here; declare new ones in this file (lead-owned).
"""

from datetime import timedelta
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

from common.cashfree import credentials_for as cashfree_credentials_for
from common.enum_overrides import AppEnumNameOverrides
from common.razorpay import credentials_for as razorpay_credentials_for
from common.redis_tls import redis_ssl_options, tcp_keepalive_options

BASE_DIR = Path(__file__).resolve().parent.parent.parent  # backend/
REPO_ROOT = BASE_DIR.parent

env = environ.Env()
if (REPO_ROOT / ".env").exists():
    environ.Env.read_env(REPO_ROOT / ".env")

# --- Core ---------------------------------------------------------------------------------

SECRET_KEY = env("DJANGO_SECRET_KEY", default="")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

DJANGO_APPS = [
    "config.apps.AdminConfig",  # django.contrib.admin with a login that locks
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "django_filters",
    "drf_spectacular",
    "django_celery_beat",
    "channels",
]
LOCAL_APPS = [
    "common",
    "apps.accounts",
    "apps.tenants",
    "apps.whatsapp",
    "apps.message_templates",
    "apps.contacts",
    "apps.campaigns",
    "apps.inbox",
    "apps.automations",
    "apps.webhooks",
    "apps.billing",
    "apps.catalog",
    "apps.orders",
    "apps.payments",
    "apps.shop",
    "apps.seller_alerts",
    "apps.analytics",
    "apps.offers",
    "apps.developer_api",
]
# daphne first so `runserver` serves ASGI (HTTP + WebSockets).
INSTALLED_APPS = ["daphne", *DJANGO_APPS, *THIRD_PARTY_APPS, *LOCAL_APPS]

MIDDLEWARE = [
    # First: health probes skip ALLOWED_HOSTS and the HTTPS redirect (see common/health.py).
    "common.health.HealthCheckMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# --- Content Security Policy (Django's built-in CSP) ----------------------------------------
# Every response from this project (JSON API, admin, webhooks) carries SECURE_CSP. The API only
# returns JSON, which a browser never runs; the policy is there so nothing Django serves can run
# injected script or be framed. The admin needs its own scripts, styles and icons from /static/
# ('self'). Views that need more set their own policy: the API docs use API_DOCS_CSP via
# csp_override (config/urls.py), and the buyer payment return page sets its header itself (the
# middleware never overwrites an existing header). The dashboard's policy is a <meta> tag built
# by frontend/vite.config.ts, since App Platform static sites cannot set response headers.
MIDDLEWARE.insert(
    MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1,
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
)
SECURE_CSP = {
    "default-src": ["'none'"],
    "script-src": ["'self'"],
    "style-src": ["'self'"],
    "img-src": ["'self'", "data:"],
    "font-src": ["'self'"],
    "connect-src": ["'self'"],
    "form-action": ["'self'"],
    "base-uri": ["'none'"],
    "frame-ancestors": ["'none'"],
}
# Swagger UI (drf-spectacular's split view: the init script is a same-origin file) loads its
# bundle and stylesheet from jsDelivr and styles itself inline.
API_DOCS_CSP = {
    **SECURE_CSP,
    "script-src": ["'self'", "https://cdn.jsdelivr.net"],
    "style-src": ["'self'", "'unsafe-inline'", "https://cdn.jsdelivr.net"],
    "img-src": ["'self'", "data:", "https://cdn.jsdelivr.net"],
}

ROOT_URLCONF = "config.urls"

# --- Routes that production hides (config/urls.py) ------------------------------------------

# Where the Django admin is mounted. Production refuses the default and leaves the admin out
# until a private path is set (common/admin_path.py).
ADMIN_PATH = env("DJANGO_ADMIN_PATH", default="").strip() or "admin/"
ADMIN_PATH_PRIVATE = False
# /api/docs/ and /api/schema/. `manage.py spectacular` works either way.
API_DOCS_ENABLED = True

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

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

# --- Data stores ----------------------------------------------------------------------------

DATABASES = {
    "default": env.db(
        "DATABASE_URL",
        default="postgres://upchatz:upchatz@localhost:5433/upchatz",
    ),
}
# Query parameters in the URL (e.g. ``?sslmode=require``) become connection OPTIONS.
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DATABASE_CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
# Bounds each connection attempt of every process (api, worker, beat, migrate); psycopg's own
# default is 130 s per address. A `connect_timeout` in the URL query wins over this default. It
# doesn't cover resolving the host name, which happens before the attempt (see the beat watchdog).
DATABASES["default"].setdefault("OPTIONS", {}).setdefault(
    "connect_timeout", env.int("DATABASE_CONNECT_TIMEOUT", default=10)
)
# Set true when connecting through PgBouncer in transaction pooling mode: server-side cursors
# (used by QuerySet.iterator()) can't survive across pooled transactions. iterator() still works,
# it just fetches each result set in one go.
DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = env.bool(
    "DATABASE_DISABLE_SERVER_SIDE_CURSORS", default=False
)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# One Redis for cache, channel layer and Celery broker. A ``rediss://`` URL turns on TLS with
# certificate verification for each of them (common.redis_tls). The inbox send limiter builds its
# own client from REDIS_URL; redis-py verifies rediss:// certificates by default there too.
REDIS_URL = env("REDIS_URL", default="redis://localhost:6379/0")
# Escape hatches for managed Redis whose certificate isn't in the system trust store: a CA bundle
# path, or the verification level (required | optional | none). Keep "required" in production.
REDIS_SSL_CA_CERTS = env("REDIS_SSL_CA_CERTS", default="")
REDIS_SSL_CERT_REQS = env("REDIS_SSL_CERT_REQS", default="required")
REDIS_SSL_OPTIONS = redis_ssl_options(
    REDIS_URL, cert_reqs=REDIS_SSL_CERT_REQS, ca_certs=REDIS_SSL_CA_CERTS
)

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": {**REDIS_SSL_OPTIONS},
    },
}

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [{"address": REDIS_URL, **REDIS_SSL_OPTIONS}]},
    },
}

# --- Auth -----------------------------------------------------------------------------------

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- I18N -----------------------------------------------------------------------------------

LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# --- Static files ---------------------------------------------------------------------------

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = env.path("MEDIA_ROOT", default=BASE_DIR / "media")

# Uploads (contact imports, inbox media, product images). MEDIA_STORAGE picks where they live:
# - "local" (default): FileSystemStorage under MEDIA_ROOT. Development only: the API, worker and
#   beat containers do not share a disk in production.
# - "s3": one S3-compatible bucket (DigitalOcean Spaces) shared by every process. `default` is
#   private with signed URLs valid for AWS_QUERYSTRING_EXPIRE seconds; `public_media` holds
#   product images as public-read objects, linked from PUBLIC_MEDIA_BASE_URL when set, else
#   https://AWS_S3_CUSTOM_DOMAIN when set, else the bucket URL. See common/storage.py.
MEDIA_STORAGE = env("MEDIA_STORAGE", default="local").strip().lower()
AWS_STORAGE_BUCKET_NAME = env("AWS_STORAGE_BUCKET_NAME", default="")
# e.g. https://blr1.digitaloceanspaces.com and blr1
AWS_S3_ENDPOINT_URL = env("AWS_S3_ENDPOINT_URL", default="") or None
AWS_S3_REGION_NAME = env("AWS_S3_REGION_NAME", default="") or None
AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID", default="")
AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY", default="")
# Optional CDN host without scheme (e.g. media.upchatz.com); used for public product images only.
AWS_S3_CUSTOM_DOMAIN = env("AWS_S3_CUSTOM_DOMAIN", default="") or None
AWS_QUERYSTRING_EXPIRE = env.int("AWS_QUERYSTRING_EXPIRE", default=3600)
AWS_S3_SIGNATURE_VERSION = "s3v4"
AWS_S3_ADDRESSING_STYLE = "virtual"
# Objects above this size spool to a temp file instead of memory while being read.
AWS_S3_MAX_MEMORY_SIZE = 5 * 1024 * 1024

if MEDIA_STORAGE == "local":
    _MEDIA_STORAGES = {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}}
elif MEDIA_STORAGE == "s3":
    _MEDIA_STORAGES = {
        "default": {"BACKEND": "common.storage.PrivateMediaStorage"},
        "public_media": {
            "BACKEND": "common.storage.PublicMediaStorage",
            "OPTIONS": {"custom_domain": AWS_S3_CUSTOM_DOMAIN},
        },
    }
else:
    raise ImproperlyConfigured(f"MEDIA_STORAGE must be 'local' or 's3', not {MEDIA_STORAGE!r}.")

STORAGES = {
    **_MEDIA_STORAGES,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# --- API ------------------------------------------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "DEFAULT_SCHEMA_CLASS": "common.schema.AutoSchema",
    "DEFAULT_FILTER_BACKENDS": (
        "common.filters.WorkspaceFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_PAGINATION_CLASS": "common.pagination.DefaultCursorPagination",
    "PAGE_SIZE": 50,
    "EXCEPTION_HANDLER": "common.exceptions.api_exception_handler",
    "DEFAULT_THROTTLE_RATES": {
        "auth": "20/min",
        # Transactional emails a client can trigger (verification resend, password reset), per
        # user or per submitted email address.
        "email_send": "5/hour",
        "webhooks": "600/min",
        # Anonymous reads of plan prices for the public website, per IP.
        "public_plans": "60/min",
        # Attempts with an UpChatz promo code (check, or checkout with one), per user and per
        # workspace.
        "promo_codes": "10/min",
        "promo_codes_day": "60/day",
    },
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("JWT_ACCESS_MINUTES", default=15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("JWT_REFRESH_DAYS", default=7)),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

# The refresh token travels only in an HttpOnly cookie (apps.accounts.cookies). Secure is off by
# default because local dev is http; prod turns it on. Domain None = host-only cookie.
AUTH_REFRESH_COOKIE_SECURE = env.bool("AUTH_REFRESH_COOKIE_SECURE", default=False)
AUTH_REFRESH_COOKIE_DOMAIN = env("AUTH_REFRESH_COOKIE_DOMAIN", default="") or None

SPECTACULAR_SETTINGS = {
    "TITLE": "UpChatz API",
    "DESCRIPTION": "Multi-tenant WhatsApp Business Platform (Cloud API) for Indian businesses.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    # Each app may define ENUM_NAME_OVERRIDES in `apps/<app>/schema_enums.py`.
    "ENUM_NAME_OVERRIDES": AppEnumNameOverrides(),
    # The fallback hook lets value-only overrides also name fields whose choices carry labels.
    "POSTPROCESSING_HOOKS": [
        "common.enum_overrides.postprocess_enum_value_fallback",
        "drf_spectacular.hooks.postprocess_schema_enums",
    ],
}

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=["http://localhost:5173"])
CORS_ALLOW_HEADERS = (
    "accept",
    "authorization",
    "content-type",
    "idempotency-key",
    "x-requested-with",
    "x-upchatz-auth",
    "x-workspace-id",
)
# The dashboard sends the refresh cookie to /api/v1/auth/ with `credentials: 'include'`.
CORS_ALLOW_CREDENTIALS = True
# No CORS on the public developer API: it is called server to server with a secret key, never
# from a browser (docs/contracts/developer-api.md).
CORS_URLS_REGEX = r"^(?!/api/v1/developer/messages).*$"
# The header that carries the caller's real IP, set by a trusted proxy in front of the app.
# Empty = REMOTE_ADDR. Only production sets it (App Platform's do-connecting-ip): elsewhere a
# client could send it. apps.developer_api.client_ip never reads X-Forwarded-For.
CLIENT_IP_HEADER = ""
# The dashboard names CSV downloads (analytics export) from this header on cross-origin setups.
CORS_EXPOSE_HEADERS = ("content-disposition",)

FRONTEND_URL = env("FRONTEND_URL", default="http://localhost:5173")

# --- Celery ---------------------------------------------------------------------------------
# Beat entries are collected from each app's optional `schedules.py` (see config/celery.py).

# Empty or unset = REDIS_URL (an empty value would otherwise make Celery fall back to AMQP).
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="") or REDIS_URL
# Without this kombu connects to rediss:// with CERT_NONE; None keeps plain redis:// as is.
CELERY_BROKER_USE_SSL = (
    redis_ssl_options(CELERY_BROKER_URL, cert_reqs=REDIS_SSL_CERT_REQS, ca_certs=REDIS_SSL_CA_CERTS)
    or None
)
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Broker connection options (kombu's Redis transport passes them to redis-py). They make a
# connection whose network path silently died (no FIN/RST, e.g. managed Valkey maintenance or a
# NAT drop) fail with an error that kombu turns into a reconnect, instead of hanging forever:
CELERY_BROKER_TRANSPORT_OPTIONS = {
    # An unacknowledged task goes back to the queue after an hour (redelivery after a lost
    # worker). Must stay above the 300 s hard time limit.
    "visibility_timeout": 3600,
    # The TCP connect only. redis-py switches to socket_timeout before the TLS handshake.
    "socket_connect_timeout": 10,
    # Bounds every blocking read or write (TLS handshake, publish, ack, restore, a pub/sub read).
    # Default None waits forever. Not the BRPOP wait: kombu reads BRPOP replies only once the
    # socket is readable and BRPOP itself times out server-side after 1 s, so this can't cause
    # reconnects on an idle queue. Commands answer in milliseconds; 30 s only fires on a dead link.
    "socket_timeout": 30,
    # Dead idle connections (the pub/sub one is idle most of the time) are noticed in about 90 s
    # instead of the kernel's 2 hours; TCP_USER_TIMEOUT covers unanswered writes (Linux).
    "socket_keepalive": True,
    "socket_keepalive_options": tcp_keepalive_options(idle=60, interval=10, count=3),
    # kombu's default, made explicit: redis-py PINGs a connection idle this long before using it,
    # and kombu checks the pub/sub connection (and with kombu 5.7 also BRPOP) on this interval.
    "health_check_interval": 25,
    # retry_on_timeout stays off on purpose: with it redis-py silently reconnects a pub/sub
    # connection without resubscribing and then blocks the worker forever (kombu issue #2957),
    # and kombu turns off batched publishing because a retried pipeline could run twice.
}
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_SOFT_TIME_LIMIT = 240
CELERY_TASK_TIME_LIMIT = 300
CELERY_TIMEZONE = TIME_ZONE
# django-celery-beat's DatabaseScheduler that keeps its last good schedule when the database fails
# and never loses a saved run time (common/beat_scheduler.py).
CELERY_BEAT_SCHEDULER = "common.beat_scheduler:ResilientDatabaseScheduler"
# Save each task's run time right after it is sent (Celery's default saves every 3 minutes), so a
# beat that is killed repeats at most its last send. Two small queries per send; while the
# database is unavailable the scheduler skips these saves and keeps the run times until it's back.
CELERY_BEAT_SYNC_EVERY = 1
CELERY_TASK_ALWAYS_EAGER = False
# How long beat retries loading the schedule at startup before it exits (code 75) so the platform
# restarts it. Keep it below BEAT_WATCHDOG_STARTUP_SECONDS.
BEAT_STARTUP_DB_RETRY_SECONDS = env.float("BEAT_STARTUP_DB_RETRY_SECONDS", default=120.0)

# Beat watchdog (common/beat_watchdog.py): a thread in `celery beat` that uses no database or
# network and ends beat (exit 71, so App Platform restarts it) when its scheduler stops ticking.
# A healthy beat ticks at least every 5 s; a slow tick (a failing database at connect_timeout, a
# broker publish that retries) takes up to about two minutes, so 4 minutes without one is a
# blocked thread (for example a DNS lookup that never returns). Before the first tick it allows
# BEAT_WATCHDOG_STARTUP_SECONDS from process start: imports, the startup schedule load and its
# retries (BEAT_STARTUP_DB_RETRY_SECONDS) and the first broker connection. Tests turn it off.
BEAT_WATCHDOG_ENABLED = env.bool("BEAT_WATCHDOG_ENABLED", default=True)
BEAT_WATCHDOG_STALL_SECONDS = env.float("BEAT_WATCHDOG_STALL_SECONDS", default=240.0)
BEAT_WATCHDOG_STARTUP_SECONDS = env.float("BEAT_WATCHDOG_STARTUP_SECONDS", default=300.0)
BEAT_WATCHDOG_CHECK_SECONDS = env.float("BEAT_WATCHDOG_CHECK_SECONDS", default=15.0)

# Worker watchdog (common/celery_watchdog.py): a thread in the worker's main process that ends the
# worker (so App Platform restarts it) when messages have waited in its queues for
# WORKER_WATCHDOG_STALL_SECONDS while it received none, it runs no task inside its time limit and
# the broker answers. A broker outage never triggers it. Only active in a prefork `celery worker`
# with a Redis broker; beat, the API and eager mode never start it. Tests turn it off.
WORKER_WATCHDOG_ENABLED = env.bool("WORKER_WATCHDOG_ENABLED", default=True)
# 4 minutes of waiting work and no message received. Long tasks don't count (240/300 s limits
# are covered by the "running task inside its time limit" rule), so this only has to outlast a
# broker reconnect (seconds). With beat's 5-minute heartbeat a stuck worker is ended within
# about 10 minutes even when nobody sends anything.
WORKER_WATCHDOG_STALL_SECONDS = env.float("WORKER_WATCHDOG_STALL_SECONDS", default=240.0)
WORKER_WATCHDOG_CHECK_SECONDS = env.float("WORKER_WATCHDOG_CHECK_SECONDS", default=30.0)
WORKER_WATCHDOG_STARTUP_GRACE_SECONDS = env.float(
    "WORKER_WATCHDOG_STARTUP_GRACE_SECONDS", default=120.0
)
# Connect and read timeout of the watchdog's own broker probe (a fresh connection each check).
WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS = env.float(
    "WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS", default=5.0
)

# --- Meta / WhatsApp Cloud API --------------------------------------------------------------

META_APP_ID = env("META_APP_ID", default="")
META_APP_SECRET = env("META_APP_SECRET", default="")
META_EMBEDDED_SIGNUP_CONFIG_ID = env("META_EMBEDDED_SIGNUP_CONFIG_ID", default="")
META_GRAPH_API_VERSION = env("META_GRAPH_API_VERSION", default="v24.0")
META_GRAPH_BASE_URL = env("META_GRAPH_BASE_URL", default="https://graph.facebook.com")
META_GRAPH_TIMEOUT_SECONDS = env.float("META_GRAPH_TIMEOUT_SECONDS", default=30.0)
META_WEBHOOK_VERIFY_TOKEN = env("META_WEBHOOK_VERIFY_TOKEN", default="")

# Dotted path of the GraphClient implementation returned by apps.whatsapp.client.get_client().
WHATSAPP_GRAPH_CLIENT = env(
    "WHATSAPP_GRAPH_CLIENT", default="apps.whatsapp.client.graph.HttpGraphClient"
)

# Fernet keys (comma-separated) for customer tokens. The first key encrypts; all keys decrypt.
TOKEN_ENCRYPTION_KEYS = env.list("TOKEN_ENCRYPTION_KEYS", default=[])

DEFAULT_PHONE_REGION = "IN"

# --- App limits -----------------------------------------------------------------------------

INVITATION_TTL_DAYS = env.int("INVITATION_TTL_DAYS", default=7)
WEBHOOK_EVENT_RETENTION_DAYS = env.int("WEBHOOK_EVENT_RETENTION_DAYS", default=30)
CONTACT_IMPORT_MAX_BYTES = env.int("CONTACT_IMPORT_MAX_BYTES", default=10 * 1024 * 1024)
CONTACT_IMPORT_MAX_ROWS = env.int("CONTACT_IMPORT_MAX_ROWS", default=100_000)

# Recipients materialised or dispatched per Celery batch while a campaign runs.
CAMPAIGN_BATCH_SIZE = env.int("CAMPAIGN_BATCH_SIZE", default=100)

# Upload caps for WhatsApp media assets by Meta media type (limits set by Meta).
WHATSAPP_MEDIA_MAX_BYTES = {
    "image": 5 * 1024 * 1024,
    "video": 16 * 1024 * 1024,
    "audio": 16 * 1024 * 1024,
    "document": 100 * 1024 * 1024,
    "sticker": 500 * 1024,
}

# Per-message cost in INR by pricing category (before GST), used only for estimates: the campaign
# cost preview, the Meta spend report and the landing cost calculator (via public-plans). Under
# Meta's current pricing for India; Meta bills the WABA directly and may change rates.
# Keys are MessageTemplate.Category values plus SERVICE; values are decimal strings.
WHATSAPP_RATE_CARD_INR = {
    "MARKETING": env("WHATSAPP_RATE_MARKETING_INR", default="0.8631"),
    "UTILITY": env("WHATSAPP_RATE_UTILITY_INR", default="0.1150"),
    "AUTHENTICATION": env("WHATSAPP_RATE_AUTHENTICATION_INR", default="0.1150"),
    "SERVICE": env("WHATSAPP_RATE_SERVICE_INR", default="0.1150"),
}
# Service (customer-initiated window) messages Meta leaves free per phone number per calendar month
# (from 1 Oct 2026), and the date the rate card above was last checked against Meta's.
WHATSAPP_FREE_SERVICE_PER_NUMBER = env.int("WHATSAPP_FREE_SERVICE_PER_NUMBER", default=1000)
WHATSAPP_RATES_AS_OF = env("WHATSAPP_RATES_AS_OF", default="2026-10-01")

# --- Realtime (Channels) --------------------------------------------------------------------

# Seconds a single-use ticket from POST /api/v1/inbox/ws-ticket/ stays valid.
WS_TICKET_TTL = env.int("WS_TICKET_TTL", default=30)
# Browser origins allowed to open /ws/v1/ (the dashboard). Defaults to the CORS origins.
WS_ALLOWED_ORIGINS = env.list("WS_ALLOWED_ORIGINS", default=CORS_ALLOWED_ORIGINS)

# --- Billing (Razorpay) ---------------------------------------------------------------------

# UpChatz's own Razorpay account. RAZORPAY_ENV picks the key pair: "test" (default) reads
# RAZORPAY_TEST_API_KEY_ID/SECRET, "live" reads RAZORPAY_API_KEY_ID/SECRET. Plan ids and the
# webhook secret differ per mode in Razorpay too, so change them along with RAZORPAY_ENV.
RAZORPAY_ENV = env("RAZORPAY_ENV", default="test").strip().lower()
RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET = razorpay_credentials_for(
    RAZORPAY_ENV, lambda name: env(name, default="")
)
RAZORPAY_WEBHOOK_SECRET = env("RAZORPAY_WEBHOOK_SECRET", default="")
# Razorpay plan ids by plan slug and interval, as JSON:
#   {"seller": {"monthly": "plan_...", "annual": "plan_..."}, "marketer": {...}, "complete": {...}}
RAZORPAY_PLAN_IDS = env.json("RAZORPAY_PLAN_IDS", default={})
# How the paid trial's first-month discount is charged (docs/contracts/billing-paid-trial.md):
# "addon" (a subscription that starts after the discounted month, with the discounted month as an
# upfront add-on) or "offer_id" (a Razorpay Offer per plan, RAZORPAY_FIRST_MONTH_OFFER_IDS).
BILLING_OFFER_MECHANISM = env("BILLING_OFFER_MECHANISM", default="addon").strip().lower()
if BILLING_OFFER_MECHANISM not in ("addon", "offer_id"):
    raise ImproperlyConfigured(
        f"BILLING_OFFER_MECHANISM must be addon or offer_id, not {BILLING_OFFER_MECHANISM!r}."
    )
# Razorpay Offer ids (offer_...) by plan slug, as JSON, for BILLING_OFFER_MECHANISM=offer_id:
#   {"seller": "offer_...", "marketer": "offer_...", "complete": "offer_..."}
RAZORPAY_FIRST_MONTH_OFFER_IDS = env.json("RAZORPAY_FIRST_MONTH_OFFER_IDS", default={})

# Seller details printed on GST tax invoices. The seller state code decides CGST+SGST vs IGST.
BILLING_SELLER_LEGAL_NAME = env("BILLING_SELLER_LEGAL_NAME", default="")
BILLING_SELLER_GSTIN = env("BILLING_SELLER_GSTIN", default="")
BILLING_SELLER_STATE_CODE = env("BILLING_SELLER_STATE_CODE", default="")
BILLING_SELLER_ADDRESS = env("BILLING_SELLER_ADDRESS", default="")
# SAC 998314: information technology design and development services (SaaS subscriptions).
BILLING_SAC_CODE = env("BILLING_SAC_CODE", default="998314")
BILLING_GST_RATE_PERCENT = env.int("BILLING_GST_RATE_PERCENT", default=18)
# Off until UpChatz is GST-registered: checkout charges the plan price and invoices record no
# GST. Turn on (with the BILLING_SELLER_* details) once registered; the dashboard follows the
# Subscription's gst_rate_percent, the landing page follows site.gstRate.
BILLING_GST_ENABLED = env.bool("BILLING_GST_ENABLED", default=False)
# Seconds before a Razorpay API call (checkout, cancel, fetch) times out.
RAZORPAY_TIMEOUT = env.float("RAZORPAY_TIMEOUT", default=20.0)

# --- Billing provider (Cashfree prepaid plans or Razorpay subscriptions) ----------------------

# Gateway for new checkouts (docs/contracts/billing-razorpay.md): razorpay offers auto-pay
# subscriptions and pay-once orders; cashfree (dormant, billing-cashfree.md) only pay-once orders.
# Existing Razorpay subscriptions keep working through /webhooks/razorpay/ whatever this says.
BILLING_PROVIDERS = ("razorpay", "cashfree")
BILLING_PROVIDER = env("BILLING_PROVIDER", default="razorpay").strip().lower()
if BILLING_PROVIDER not in BILLING_PROVIDERS:
    raise ImproperlyConfigured(
        f"BILLING_PROVIDER must be one of {', '.join(BILLING_PROVIDERS)}, not {BILLING_PROVIDER!r}."
    )
# sandbox uses the test keys (TEST_CASHFREE_API_APP_ID, TEST_CASHFREE_API_SECRET), production the
# live keys (CASHFREE_API_APP_ID, CASHFREE_API_SECRET). Missing keys don't stop settings from
# loading; checkout answers 503 instead. The secret also verifies Cashfree webhook signatures.
CASHFREE_ENV = env("CASHFREE_ENV", default="sandbox").strip().lower()
BILLING_CASHFREE_APP_ID, BILLING_CASHFREE_SECRET = cashfree_credentials_for(
    CASHFREE_ENV, lambda name: env(name, default="")
)
# Seconds before a Cashfree API call times out (billing and sellers' payment links).
CASHFREE_TIMEOUT = env.float("CASHFREE_TIMEOUT", default=20.0)

# --- Commerce (sell on WhatsApp) ------------------------------------------------------------

# Absolute base URL of this API as the internet sees it; builds the per-seller Razorpay webhook
# URLs shown in the dashboard.
PUBLIC_API_BASE_URL = env("PUBLIC_API_BASE_URL", default="http://localhost:8000")
# Absolute public base URL for product images (a CDN or public bucket). Meta fetches catalog
# images from it, so it must be reachable over HTTPS from the internet. Empty = serve MEDIA_URL
# from PUBLIC_API_BASE_URL.
PUBLIC_MEDIA_BASE_URL = env("PUBLIC_MEDIA_BASE_URL", default="")
# Razorpay payment link lifetime, and the local deadline after which an unpaid checkout expires
# and releases its stock (kept a few minutes longer than the link).
PAYMENT_LINK_EXPIRY_MINUTES = env.int("PAYMENT_LINK_EXPIRY_MINUTES", default=30)
ORDER_CHECKOUT_TTL_MINUTES = env.int("ORDER_CHECKOUT_TTL_MINUTES", default=35)
# Minutes after a payment link is sent before the buyer gets one reminder to pay (0 = off).
ORDER_PAYMENT_REMINDER_MINUTES = env.int("ORDER_PAYMENT_REMINDER_MINUTES", default=15)

# UpChatz's own WhatsApp number that sends order alerts to sellers' personal numbers. Lives in
# the UpChatz WABA (not a seller's); empty disables seller alerts.
PLATFORM_WA_WABA_ID = env("PLATFORM_WA_WABA_ID", default="")
PLATFORM_WA_PHONE_NUMBER_ID = env("PLATFORM_WA_PHONE_NUMBER_ID", default="")
PLATFORM_WA_DISPLAY_PHONE_NUMBER = env("PLATFORM_WA_DISPLAY_PHONE_NUMBER", default="")
# System-user token for the UpChatz WABA. Secret: never log or serialize it.
PLATFORM_WA_ACCESS_TOKEN = env("PLATFORM_WA_ACCESS_TOKEN", default="")

# --- Email ----------------------------------------------------------------------------------

EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="UpChatz <no-reply@upchatz.com>")
EMAIL_REPLY_TO = env("EMAIL_REPLY_TO", default="support@upchatz.com")
# Resend HTTP API (common.mail_backends.ResendEmailBackend); prod uses it when the key is set.
RESEND_API_KEY = env("RESEND_API_KEY", default="")
RESEND_TIMEOUT = env.float("RESEND_TIMEOUT", default=15.0)
# Public marketing site, linked from emails.
SITE_URL = env("SITE_URL", default="https://upchatz.com")
# Seconds a password reset link stays valid (Django's token generator reads this).
PASSWORD_RESET_TIMEOUT = env.int("PASSWORD_RESET_TIMEOUT", default=3600)
EMAIL_VERIFICATION_MAX_AGE_DAYS = env.int("EMAIL_VERIFICATION_MAX_AGE_DAYS", default=3)
# ISO date or datetime: accounts created from then on must confirm their email before connecting a
# number, sending a campaign or inviting people. Empty = off (common/email_verification.py).
EMAIL_VERIFICATION_REQUIRED_FROM = env("EMAIL_VERIFICATION_REQUIRED_FROM", default="")

# --- Observability --------------------------------------------------------------------------

SENTRY_DSN = env("SENTRY_DSN", default="")
# Secret URL of an uptime monitor, pinged every 5 minutes (common.tasks.send_heartbeat).
HEARTBEAT_URL = env("HEARTBEAT_URL", default="").strip()

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "default": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
    },
    # No UpChatz API key ever reaches a log line (common/log_redaction.py).
    "filters": {"redact_api_keys": {"()": "common.log_redaction.RedactApiKeys"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "default",
            "filters": ["redact_api_keys"],
        },
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
    "loggers": {
        "httpx": {"level": "WARNING"},
        "httpcore": {"level": "WARNING"},
    },
}
