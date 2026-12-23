from pathlib import Path
import os
from dotenv import load_dotenv
import dj_database_url

from core.envparse import parse_bool, parse_int

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv()  # pentru .env local

_INSECURE_SECRET_KEY = "dev-secret-key-local-only"  # nosec B105: dev-only default; refused when DATABASE_URL is set
SECRET_KEY = os.getenv("SECRET_KEY", _INSECURE_SECRET_KEY)

DEBUG = os.getenv("DEBUG", "False") == "True"

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if host.strip()
]

_csrf_trusted_origins = os.getenv("CSRF_TRUSTED_ORIGINS")
CSRF_TRUSTED_ORIGINS = (
    [origin.strip() for origin in _csrf_trusted_origins.split(",") if origin.strip()]
    if _csrf_trusted_origins else []
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "planner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.ContentSecurityPolicyMiddleware",
    "core.middleware.PrivatePagesNoStoreMiddleware",
    # Innermost on purpose: its redirects still get the security headers above.
    "planner.middleware.SubscriptionAccessMiddleware",
]

ROOT_URLCONF = "core.urls"
WSGI_APPLICATION = "core.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "planner.context_processors.billing",
                "planner.context_processors.contact",
            ],
        },
    },
]

DATABASE_URL = os.environ.get("DATABASE_URL")

if DATABASE_URL:

    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            # The free Render instance spins down on idle, so a pooled
            # connection can go stale between requests; without this,
            # Django reuses it blindly and the first query after a wake-up
            # fails with "SSL connection has been closed unexpectedly".
            conn_health_checks=True,
            ssl_require=True,
        )
    }
else:

    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# DATABASE_URL is only set in the deployed (Render) environment, so it also
# doubles as the signal for "are we running in production" for these settings.
# (Not DEBUG: CI/tests also run with DEBUG=False but no DATABASE_URL, and
# must not be blocked by the production-only SECRET_KEY requirement below.)
if DATABASE_URL and SECRET_KEY == _INSECURE_SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY is not set. Define it in the environment before deploying."
    )

# How many trusted reverse proxies sit in front of the app. Used to read the
# real client IP from X-Forwarded-For for rate limiting (see planner/decorators.py).
# 0 locally; 1 on Render unless NUM_PROXIES says otherwise (e.g. 2 behind an
# extra CDN). Too low a number only makes limits stricter, never weaker.
NUM_PROXIES = int(os.getenv("NUM_PROXIES", "1" if DATABASE_URL else "0"))

if DATABASE_URL:
    SECURE_SSL_REDIRECT = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "planner.validators.RomanianMinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ro"
TIME_ZONE = "Europe/Bucharest"
# On so Django's own messages (password rules, form errors, month names in
# dates) come out in Romanian. The app's own texts are written in Romanian directly.
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

if DEBUG:
    STATICFILES_DIRS = [
        BASE_DIR / "planner" / "static",
    ]
    # Serve static files straight from their source folders in dev, so CSS/JS
    # changes show up on refresh without running collectstatic every time.
    WHITENOISE_USE_FINDERS = True

# Django 5.1+ ignores STATICFILES_STORAGE; STORAGES is the setting that counts.
# Hashed, compressed static files in production (where collectstatic runs) give
# every deploy new file names, so browsers never keep serving stale CSS.
# Locally and in CI no collectstatic runs, so the plain storage is used there.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if DATABASE_URL
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        )
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Free trial granted when an account is created (days). Override with TRIAL_DAYS.
TRIAL_DAYS = parse_int("TRIAL_DAYS", os.getenv("TRIAL_DAYS"), default=30, minimum=1, maximum=365)

# Master switch for the paywall. OFF by default: while it is off the app behaves
# exactly as before and nobody is ever blocked. Turn it on (BILLING_ENFORCED=True)
# only after payments work, so a user whose trial ended has a way to subscribe.
# Public contact address shown on the login, landing and legal pages. Override with CONTACT_EMAIL.
CONTACT_EMAIL = (os.getenv("CONTACT_EMAIL") or "lexu22deea@gmail.com").strip()

# Where the Django admin lives. Set ADMIN_URL in the environment to move it off the guessable /admin/.
ADMIN_URL = (os.getenv("ADMIN_URL") or "admin/").strip("/") + "/"

BILLING_ENFORCED = parse_bool("BILLING_ENFORCED", os.getenv("BILLING_ENFORCED"))

# Whether the Subscribe button may start a real checkout. Stays off until payments exist.
BILLING_CHECKOUT_ENABLED = parse_bool("BILLING_CHECKOUT_ENABLED", os.getenv("BILLING_CHECKOUT_ENABLED"))

# Stripe. Secrets come from the environment only (never from the repository).
# STRIPE_PRICE_ID is the id of the recurring Price created in the Stripe dashboard.
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
STRIPE_PRICE_ID = os.getenv("STRIPE_PRICE_ID", "").strip()

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "home"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
    },
    "root": {
        "handlers": ["console"],
        "level": os.getenv("DJANGO_LOG_LEVEL", "INFO"),
    },
}

# Error monitoring — a no-op until SENTRY_DSN is set (e.g. once a free
# Sentry account exists), so this is safe to leave in place either way.
SENTRY_DSN = os.getenv("SENTRY_DSN", "")

if SENTRY_DSN:
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[DjangoIntegration()],
        send_default_pii=False,
        environment="production" if DATABASE_URL else "development",
        traces_sample_rate=0.1,
    )




# Landing page offer. Left empty until the real values are decided: the page then
# shows "[PREȚ]" / "[NUMĂR]" so nothing invented is ever shown as fact.
ZORI_PRICE_YEAR = os.getenv("ZORI_PRICE_YEAR", "").strip()
ZORI_PRICE_MONTH = os.getenv("ZORI_PRICE_MONTH", "").strip()
ZORI_REFUND_DAYS = os.getenv("ZORI_REFUND_DAYS", "").strip()

# Optional landing page extras. Nothing is shown until a real value is set here:
# the page never makes up a note or a testimonial.
ZORI_FOUNDER_NOTE = os.getenv("ZORI_FOUNDER_NOTE", "").strip()   # a few lines, written by the founder
ZORI_QUOTE = os.getenv("ZORI_QUOTE", "").strip()                 # a real quote, with the person's consent
ZORI_QUOTE_BY = os.getenv("ZORI_QUOTE_BY", "").strip()           # e.g. first name
