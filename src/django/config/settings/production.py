"""
Production settings: Granian on loopback behind a TLS-terminating reverse proxy

- Uses SQLite for database
- Uses file-based cache
- Redirects plain HTTP to HTTPS, sends HSTS and marks cookies Secure
- ALLOWED_HOSTS comes from DJANGO_ALLOWED_HOSTS

Start the app through ``config.wsgi_proxy``. That entrypoint is the only place
that trusts ``X-Forwarded-Proto`` and ``X-Forwarded-For``, and only from a
loopback peer, so these settings define neither ``SECURE_PROXY_SSL_HEADER`` nor
``USE_X_FORWARDED_HOST``: the proxy must pass the original ``Host`` header. A
plain-HTTP request to the application port is answered with a redirect; a
loopback health probe sends ``X-Forwarded-Proto: https`` like the proxy does.
"""

# Import the base settings
from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa

DEBUG = False

# SECRET CONFIGURATION
# ------------------------------------------------------------------------------
# See: https://docs.djangoproject.com/en/dev/ref/settings/#secret-key
# Raises ImproperlyConfigured exception if DJANGO_SECRET_KEY not in os.environ
SECRET_KEY = env("DJANGO_SECRET_KEY")  # noqa

# Use Whitenoise to serve static files
# See: https://whitenoise.readthedocs.io/
WHITENOISE_MIDDLEWARE = [
    "whitenoise.middleware.WhiteNoiseMiddleware",
]
MIDDLEWARE = WHITENOISE_MIDDLEWARE + MIDDLEWARE  # noqa

# SECURITY CONFIGURATION
# ------------------------------------------------------------------------------
# See https://docs.djangoproject.com/en/dev/ref/middleware/#module-django.middleware.security
# and https://docs.djangoproject.com/en/dev/howto/deployment/checklist/#run-manage-py-check-deploy

# HSTS: 180 days, matching homepage and python-podcast; override for a staged rollout.
SECURE_HSTS_SECONDS = env.int("DJANGO_SECURE_HSTS_SECONDS", default=15552000)  # noqa
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool(  # noqa
    "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", default=True
)
SECURE_CONTENT_TYPE_NOSNIFF = env.bool(  # noqa
    "DJANGO_SECURE_CONTENT_TYPE_NOSNIFF", default=True
)
SECURE_BROWSER_XSS_FILTER = True
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)  # noqa
# The agent fetches the maintenance-window state over plain loopback HTTP and
# sends no X-Forwarded-Proto; a redirect to HTTPS would fail its fetch open.
SECURE_REDIRECT_EXEMPT = [r"^maintenance/until/[0-9]{1,12}/$"]
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_PRELOAD = True

# SITE CONFIGURATION
# ------------------------------------------------------------------------------
# Hosts/domain names that are valid for this site
# See https://docs.djangoproject.com/en/dev/ref/settings/#allowed-hosts
# Use wildcard for all subdomains of the IDN domain (punycode)
ALLOWED_HOSTS = env.list(  # noqa
    "DJANGO_ALLOWED_HOSTS",
    default=[
        ".xn--wersdrfer-47a.de",  # Wildcard for all subdomains
        "localhost",  # For local testing
    ],
)

# CSRF Trusted Origins - must include scheme and use punycode for IDN.
# Exact origins only: a "https://*.<domain>" wildcard would let any sibling
# subdomain pass the Origin check, and such a site can plant a csrftoken cookie
# on the parent domain, so one compromised sibling could forge NyxBoard POSTs.
CSRF_TRUSTED_ORIGINS = env.list(  # noqa
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    default=["https://nyxmon.home.xn--wersdrfer-47a.de"],
)
# END SITE CONFIGURATION

INSTALLED_APPS += [  # noqa
    "granian",
]


# Static Assets
# ------------------------
# STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

STORAGES["staticfiles"]["BACKEND"] = (  # noqa
    "whitenoise.storage.CompressedManifestStaticFilesStorage"
)


# TEMPLATE CONFIGURATION
# ------------------------------------------------------------------------------
# In production, we don't want to use the custom template loader
# since nyxboard is installed as a package

# Remove loaders if it exists to avoid conflict with APP_DIRS
if "loaders" in TEMPLATES[0]["OPTIONS"]:  # noqa
    del TEMPLATES[0]["OPTIONS"]["loaders"]  # noqa

# Make sure APP_DIRS is True to find templates in installed packages
TEMPLATES[0]["APP_DIRS"] = True  # noqa

# DATABASE CONFIGURATION
# ------------------------------------------------------------------------------

# Use SQLite in production with DATABASE_URL
# This allows for potential future DB changes without code modification
if env("DATABASE_URL", default=None):  # noqa
    DATABASES["default"] = env.db("DATABASE_URL")  # noqa
# Otherwise use the default SQLite configuration from base.py

# CACHING
# ------------------------------------------------------------------------------

# Caching
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": env("DJANGO_CACHE_LOCATION"),  # noqa
        "TIMEOUT": 600,
        "OPTIONS": {"MAX_ENTRIES": 10000},
    }
}
CACHE_MIDDLEWARE_ALIAS = "default"
CACHE_MIDDLEWARE_SECONDS = 600
CACHE_MIDDLEWARE_KEY_PREFIX = "nyxmon"

# Logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "root": {
        "level": "WARNING",
        "handlers": [
            "console",
        ],
    },
    "formatters": {
        "verbose": {
            "format": "%(levelname)s %(asctime)s %(module)s "
            "%(process)d %(thread)d %(message)s"
        },
    },
    "handlers": {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "loggers": {
        "django.db.backends": {
            "level": "ERROR",
            "handlers": [
                "console",
            ],
            "propagate": False,
        },
        "django.security.DisallowedHost": {
            "level": "ERROR",
            "handlers": [
                "console",
            ],
            "propagate": False,
        },
        "cast": {
            "handlers": [
                "console",
            ],
            "propagate": True,
            "level": "DEBUG",
        },
        "indieweb": {
            "handlers": [
                "console",
            ],
            "propagate": True,
            "level": "DEBUG",
        },
    },
}

# Custom Admin URL, use {% url 'admin:index' %}
ADMIN_URL = env("DJANGO_ADMIN_URL")  # noqa
# /health/ is reserved for unauthenticated probes such as /health/monitor/,
# which is routed before the admin and would shadow admin pages below it.
if ADMIN_URL.split("/", 1)[0] == "health":
    raise ImproperlyConfigured(
        "DJANGO_ADMIN_URL must not use the reserved health/ prefix"
    )
