"""
WSGI application wrapper for Granian with proxy headers support.

This wrapper ensures that Granian properly handles X-Forwarded-Proto
and other proxy headers when running behind Traefik reverse proxy.
"""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.production")

from django.core.wsgi import get_wsgi_application
from granian.utils.proxies import wrap_wsgi_with_proxy_headers

# Create the Django WSGI application
_app = get_wsgi_application()

# Trust proxy connections from loopback addresses
# Traefik connects to Granian via 127.0.0.1 (loopback)
TRUSTED = ["127.0.0.1", "::1"]

# Wrap the Django app with Granian's proxy headers handler: it takes the
# client address from X-Forwarded-For when a trusted host forwards it.
_proxied = wrap_wsgi_with_proxy_headers(_app, trusted_hosts=TRUSTED)


def application(environ, start_response):
    """Set ``request.scheme`` from X-Forwarded-Proto of a trusted peer.

    Since granian 2.8 its wrapper applies X-Forwarded-Proto only together with
    an X-Forwarded-For; loopback probes send just the proto (and Traefik both),
    so this keeps granian 2.7's behaviour: the direct peer decides.
    """
    if environ.get("REMOTE_ADDR") in TRUSTED:
        proto = environ.get("HTTP_X_FORWARDED_PROTO")
        if proto in {"http", "https"}:
            environ["wsgi.url_scheme"] = proto
    return _proxied(environ, start_response)
