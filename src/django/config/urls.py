from django.conf import settings
from django.contrib import admin
from django.urls import path, include

from nyxboard.probes import monitor_freshness

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    # Unauthenticated probe for external watchers; see nyxboard.probes.
    path("health/monitor/", monitor_freshness, name="monitor_freshness"),
    path("", include("nyxboard.urls", namespace="nyxboard")),
]

if settings.DEBUG:
    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar  # type: ignore[import]

        urlpatterns = [
            path("__debug__/", include(debug_toolbar.urls)),
        ] + urlpatterns
