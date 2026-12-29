"""Unauthenticated probes for watchers outside NyxBoard.

A reachable dashboard says nothing about the monitor: the web app keeps
answering when the agent that runs the checks has stopped. The freshness probe
therefore measures the completion time (``Result.created_at``) of the newest
result of any enabled check with a positive interval.

The probes are deliberately outside ``nyxboard.urls`` and its login
requirement: an external watcher (or the agent) cannot log in. Their responses
carry only a status word or a window's end, never a check name, target or
result content.

The maintenance-window state is the endpoint ``nyxboard.maintenance`` points a
check's ``notification_suppression`` at.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import OuterRef, Subquery
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .maintenance import endpoint_payload
from .models import RECENT_RESULT_ORDERING, HealthCheck, Result

#: A result stamped this far ahead of the web app's clock is not trusted: the
#: clock has stepped back and the result no longer proves a running monitor.
FUTURE_TOLERANCE = timedelta(seconds=60)


def current_time() -> datetime:
    """Return the probe's clock; tests replace it with a fixed instant."""
    return timezone.now()


def freshness_limit(shortest_interval: int) -> timedelta:
    """Return the maximum age of the newest result that still counts as fresh.

    Args:
        shortest_interval: The shortest interval in seconds among the enabled
            checks with a positive interval.

    Returns:
        ``NYXBOARD_FRESHNESS_SECONDS``, raised to twice the shortest interval
        so a schedule slower than the configured window cannot read as stale.
    """
    return timedelta(
        seconds=max(settings.NYXBOARD_FRESHNESS_SECONDS, 2 * shortest_interval)
    )


def _probe_response(status: str, code: int) -> HttpResponse:
    return HttpResponse(f"{status}\n", status=code, content_type="text/plain")


@never_cache
@require_safe
def monitor_freshness(request: HttpRequest) -> HttpResponse:
    """Answer 200 while the monitor keeps storing results, otherwise 503.

    A fresh error result is as good a sign of life as a fresh OK result.

    Returns:
        ``200 fresh`` when the newest result of an enabled, scheduled check is
        within the freshness limit; ``503 stale`` when it is older or stamped
        implausibly far in the future; ``503 missing`` when no such check or
        result exists (including a first start before the first result).
    """
    # One statement, so the intervals and the newest results come from the same
    # SQLite snapshot. The health_check_id index supplies one result per check.
    # Checks without results still contribute to the shortest interval.
    newest = Result.objects.filter(health_check_id=OuterRef("pk")).order_by(
        *RECENT_RESULT_ORDERING
    )
    checks = list(
        HealthCheck.objects.filter(disabled=False, check_interval__gt=0).values_list(
            "check_interval",
            Subquery(newest.values("id")[:1]),
            Subquery(newest.values("created_at")[:1]),
        )
    )
    stored = [(result_id, at) for _, result_id, at in checks if result_id is not None]
    if not stored:
        return _probe_response("missing", 503)
    shortest = min(interval for interval, _, _ in checks)
    # The highest id was stored last, whatever the clock showed then.
    age = current_time() - max(stored)[1]
    if -FUTURE_TOLERANCE <= age <= freshness_limit(shortest):
        return _probe_response("fresh", 200)
    return _probe_response("stale", 503)


@never_cache
@require_safe
def maintenance_window_state(request: HttpRequest, until: str) -> JsonResponse:
    """Serve the state of a maintenance window ending at epoch second ``until``.

    Stateless: the window's end is part of the URL that ``nyxboard.maintenance``
    writes into a check's ``notification_suppression`` block, and the answer
    depends only on this app's clock. It carries no check name or target, so
    it needs no login (the agent cannot log in).
    """
    now = int(current_time().timestamp())
    return JsonResponse(endpoint_payload(int(until), now))
