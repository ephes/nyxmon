from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path

from nyxboard.probes import maintenance_window_state, monitor_freshness

urlpatterns = [
    # Unauthenticated probe for external watchers; see nyxboard.probes. Listed
    # before the configurable admin prefix so that prefix cannot shadow it.
    path("health/monitor/", monitor_freshness, name="monitor_freshness"),
    # Unauthenticated, stateless maintenance-window state for the agent's
    # notification suppression; see nyxboard.maintenance.
    re_path(
        r"^maintenance/until/(?P<until>[0-9]{1,12})/$",
        maintenance_window_state,
        name="maintenance_window_state",
    ),
    path(settings.ADMIN_URL, admin.site.urls),
    path("", include("nyxboard.urls", namespace="nyxboard")),
]

if settings.DEBUG:
    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar  # type: ignore[import]

        urlpatterns = [
            path("__debug__/", include(debug_toolbar.urls)),
        ] + urlpatterns
