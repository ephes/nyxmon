from django.db import transaction
from django.utils.crypto import constant_time_compare
from django.db.models import Case, F, PositiveIntegerField, Prefetch, Q, When
from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse, QueryDict
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST
import json
import re
from datetime import datetime, timezone
from time import time
from urllib.parse import urlsplit

from .auth import nyxboard_login_required
from .deletion import DELETE_CONFLICT, delete_confirmed, deletion_revision
from .timestamps import usable_epoch as _usable_epoch
from .models import (
    RECENT_RESULT_ORDERING,
    STATUS_RESULT_LIMIT,
    CheckNotificationState,
    CollectorIncident,
    Service,
    HealthCheck,
    Result,
    StatusChoices,
)
from .forms import (
    DEFINITION_FIELDS,
    check_definition_revision,
    current_definition_rows,
    DefinitionConflict,
    EDIT_CONFLICT,
    SERVICE_EDIT_CONFLICT,
    ServiceForm,
    HttpHealthCheckForm,
    DnsHealthCheckForm,
    SmtpHealthCheckForm,
    ImapHealthCheckForm,
    TcpHealthCheckForm,
    PingHealthCheckForm,
    JsonMetricsHealthCheckForm,
    GenericHealthCheckForm,
)
from nyxmon.domain import CheckStatus, CheckType

#: The single ``collector_incident`` row carrying the site connectivity
#: lifecycle. Mirrors ``nyxmon.adapters.site_connectivity.SITE_INCIDENT_KEY``;
#: kept as a literal so the dashboard does not import the agent's adapters.
SITE_INCIDENT_KEY = "site:connectivity"

#: Path states that make a path worth naming in the dashboard banner.
SITE_BANNER_STATES = ("down", "recovering")

# Fixed vocabulary shared with the observer's path/state contract. Keep these
# local so rendering never imports agent adapters or sorts restored JSON keys.
SITE_BANNER_PATHS = ("dns", "ipv4", "ipv6")
SITE_PATH_STATES = ("up", "failing", "down", "recovering", "unobserved")

#: How old ``observed_at`` may be before the banner stops presenting the payload
#: as a current observation. The worker distrusts its own snapshot after three
#: probe intervals; the dashboard uses a laxer ten minutes, so a single slow or
#: skipped round does not make the label flap.
SITE_OBSERVATION_STALE_SECONDS = 600

# Form class registry for per-type forms
FORM_CLASSES = {
    CheckType.HTTP: HttpHealthCheckForm,
    CheckType.JSON_HTTP: HttpHealthCheckForm,  # Reuse for now
    CheckType.DNS: DnsHealthCheckForm,
    CheckType.TCP: TcpHealthCheckForm,
    CheckType.PING: PingHealthCheckForm,
    CheckType.SMTP: SmtpHealthCheckForm,
    CheckType.IMAP: ImapHealthCheckForm,
    CheckType.JSON_METRICS: JsonMetricsHealthCheckForm,
}


def _format_epoch(value):
    """Render a Unix timestamp as a readable UTC string, or ``None``.

    Args:
        value: Anything a payload might carry in a timestamp field.

    Returns:
        ``"%b %-d, %H:%M UTC"`` for a usable positive epoch, otherwise ``None``.
    """
    epoch = _usable_epoch(value)
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%b %-d, %H:%M UTC")


def site_connectivity_banner():
    """Build the dashboard banner for the site connectivity incident.

    Reads the single ``collector_incident`` row the observer maintains. A
    banner is shown when the row's payload says an outage is active, or when it
    still carries recovery summaries that have not been delivered yet.

    The banner reports what the observer measured, never what the worker does
    about it: the dashboard cannot see the worker's mode, so whether dependent
    alerts are actually held is stated as the condition it is.

    Returns:
        A context dict with ``paths`` (name, state and formatted ``down_since``
        of every path that is down or recovering), ``active``,
        ``summary_pending``, ``incident_id``, the formatted ``observed_at`` of
        the last probe round and ``stale`` (the round is more than
        :data:`SITE_OBSERVATION_STALE_SECONDS` old, in the future, or its
        timestamp is unusable, so the observer may be stopped or clocks skewed);
        or an ``invalid_evidence`` context for malformed path evidence that
        carries only ``summary_pending``, ``observed_at`` and ``stale``.
        Returns ``None`` when there is no row, nothing to report, or the
        top-level payload is unreadable. Only admitted scalar fields reach the
        context; arbitrary stored keys and nested data are never copied.
    """
    try:
        incident = CollectorIncident.objects.filter(
            incident_key=SITE_INCIDENT_KEY
        ).first()
    except Exception:
        return None
    if incident is None:
        return None
    payload = incident.payload
    if not isinstance(payload, dict):
        return None

    active = payload.get("phase") == "active"
    raw_summaries = payload.get("summaries")
    summary_pending = bool(raw_summaries) and isinstance(raw_summaries, list)
    if not active and not summary_pending:
        return None

    observed_at = payload.get("observed_at")
    # Validate before arithmetic, retaining subsecond precision for clock skew.
    stale = _usable_epoch(observed_at) is None or not (
        0 <= time() - observed_at <= SITE_OBSERVATION_STALE_SECONDS
    )
    # Bounded scalars only; kept even for malformed path evidence, because a
    # stale observation is the most useful hint that the observer stopped.
    freshness = {"observed_at": _format_epoch(observed_at), "stale": stale}
    invalid = {
        "invalid_evidence": True,
        "summary_pending": summary_pending,
        **freshness,
    }

    paths = []
    raw_paths = payload.get("paths")
    # Admit the inventory before iterating: at most three entries reach
    # projection, even when a restored incident has a huge path mapping.
    if (
        not isinstance(raw_paths, dict)
        or len(raw_paths) > len(SITE_BANNER_PATHS)
        or any(name not in SITE_BANNER_PATHS for name in raw_paths)
    ):
        return invalid
    for name in SITE_BANNER_PATHS:
        if name not in raw_paths:
            continue
        values = raw_paths[name]
        if not isinstance(values, dict):
            return invalid
        state = values.get("state")
        if state not in SITE_PATH_STATES:
            return invalid
        if state in SITE_BANNER_STATES:
            paths.append(
                {
                    "name": name,
                    "state": state,
                    "down_since": _format_epoch(values.get("down_since")),
                }
            )

    incident_id = payload.get("incident_id")
    return {
        "active": active,
        "summary_pending": summary_pending,
        "incident_id": _usable_epoch(incident_id)
        if isinstance(incident_id, int)
        else None,
        "paths": paths,
        **freshness,
    }


def _site_connectivity_badge(result):
    """Return ``"held"``, ``"observed"`` or ``None`` for one stored result.

    A result whose ``data`` carries ``site_connectivity`` was evaluated against
    the site state. ``held: true`` means its notification was deferred;
    anything else means the judgement was only recorded, which is what
    ``observe`` mode and an exhausted hold look like.
    """
    data = getattr(result, "data", None)
    if not isinstance(data, dict):
        return None
    metadata = data.get("site_connectivity")
    if not isinstance(metadata, dict):
        return None
    return "held" if metadata.get("held") is True else "observed"


def _checks_with_recent_results(*, using=None):
    # A window per check fetches at most five samples, including timestamp ties.
    return HealthCheck.objects.using(using).prefetch_related(
        Prefetch(
            "results",
            queryset=Result.objects.using(using).order_by(*RECENT_RESULT_ORDERING)[
                :STATUS_RESULT_LIMIT
            ],
            to_attr="recent_results",
        )
    )


def _services_with_recent_results(*, using=None):
    return Service.objects.using(using).prefetch_related(
        Prefetch("healthcheck_set", queryset=_checks_with_recent_results(using=using))
    )


def _load_services_with_recent_results():
    alias = Service.objects.db
    with transaction.atomic(using=alias):
        return list(_services_with_recent_results(using=alias))


def _project_service_statuses(services):
    for service in services:
        for check in service.healthcheck_set.all():
            check.dashboard_status = check.get_status()
        service.dashboard_status = service.get_status()


def _check_mode(check: HealthCheck, current_time: float) -> str:
    if not check.disabled and (
        check.status == CheckStatus.PROCESSING or check.next_check_time <= current_time
    ):
        return "due"
    return "normal"


@nyxboard_login_required
def dashboard(request):
    """Display services and checks using bounded request-local evidence."""
    services = _load_services_with_recent_results()
    _project_service_statuses(services)

    # Dictionary to map check IDs to their last result
    check_results = {}

    current_time = time()
    for service in services:
        for check in service.healthcheck_set.all():
            check.check_mode = _check_mode(check, current_time)
            check.last_result = (
                check.recent_results[0] if check.recent_results else None
            )
            if check.last_result:
                check_results[check.id] = {
                    "formatted_time": check.last_result.created_at.strftime(
                        "%b %-d, %H:%M"
                    ),
                    "timestamp": int(check.last_result.created_at.timestamp()),
                    "status": check.last_result.status,
                }

    # Create a JSON object with only the essential check result data
    check_results_json = {}
    for check_id, result_data in check_results.items():
        check_results_json[str(check_id)] = {
            "formattedTime": result_data["formatted_time"]
        }

    context = {
        "services": services,
        "has_checks": any(service.healthcheck_set.all() for service in services),
        "status_choices": StatusChoices,
        "theme": request.session.get("theme", "light"),
        "check_results_json": json.dumps(check_results_json),
        "check_results": check_results_json,
        "site_connectivity": site_connectivity_banner(),
        "status_line": _status_line(services),
    }

    return render(request, "nyxboard/dashboard.html", context)


# Service CRUD views
@nyxboard_login_required
def service_list(request):
    """
    Display a list of all services.
    """
    services = _load_services_with_recent_results()
    _project_service_statuses(services)
    return render(request, "nyxboard/service_list.html", {"services": services})


@nyxboard_login_required
def service_detail(request, service_id):
    """
    Display details of a specific service.
    """
    alias = Service.objects.db
    with transaction.atomic(using=alias):
        service = get_object_or_404(
            _services_with_recent_results(using=alias), id=service_id
        )
    _project_service_statuses([service])
    health_checks = service.healthcheck_set.all()
    return render(
        request,
        "nyxboard/service_detail.html",
        {"service": service, "health_checks": health_checks},
    )


@nyxboard_login_required
def service_create(request):
    """
    Create a new service.
    """
    if request.method == "POST":
        form = ServiceForm(request.POST)
        if form.is_valid():
            service = form.save()
            return redirect("nyxboard:service_detail", service_id=service.id)
    else:
        form = ServiceForm()

    return render(
        request,
        "nyxboard/service_form.html",
        {
            "form": form,
            "action": "Create",
            "form_title": "Service",
            "back_url": reverse("nyxboard:service_list"),
        },
    )


@nyxboard_login_required
def service_update(request, service_id):
    """
    Update an existing service.
    """
    service = Service.objects.filter(id=service_id).first()
    deleted = service is None
    if deleted:
        if request.method != "POST" or "name" not in request.POST:
            get_object_or_404(Service, id=service_id)
        service = Service(id=service_id)
    response_status = 200
    if request.method == "POST":
        form = ServiceForm(request.POST, instance=service, require_revision=True)
        valid = form.is_valid()
        if deleted:
            form.add_error(None, SERVICE_EDIT_CONFLICT)
            response_status = 409
        elif form.has_error("definition_revision", "conflict"):
            response_status = 409
        elif valid:
            try:
                form.save()
            except DefinitionConflict:
                form.add_error(None, SERVICE_EDIT_CONFLICT)
                response_status = 409
            else:
                return redirect("nyxboard:service_detail", service_id=service.id)
    else:
        form = ServiceForm(instance=service, require_revision=True)

    return render(
        request,
        "nyxboard/service_form.html",
        {
            "form": form,
            "service": service,
            "action": "Update",
            "form_title": "Service",
            "back_url": reverse("nyxboard:service_detail", args=[service.id]),
        },
        status=response_status,
    )


@nyxboard_login_required
@require_http_methods(["GET", "HEAD", "POST"])
def service_delete(request, service_id):
    """
    Delete a service.
    """
    conflict = False
    if request.method == "POST":
        service, deleted, children = delete_confirmed(
            Service, service_id, request.POST.get("definition_revision")
        )
        if deleted:
            return redirect("nyxboard:service_list")
        conflict = True
    else:
        alias = Service.objects.db
        with transaction.atomic(using=alias):
            service = get_object_or_404(Service.objects.using(alias), id=service_id)
            children = list(
                service.healthcheck_set.using(alias)
                .only(*DEFINITION_FIELDS)
                .order_by("pk")
            )
    return render(
        request,
        "nyxboard/service_confirm_delete.html",
        {
            "service": service,
            "children": children,
            "definition_revision": deletion_revision(service, children=children),
            "conflict": DELETE_CONFLICT if conflict else None,
        },
        status=409 if conflict else 200,
    )


# HealthCheck CRUD views
#: Status values the health check list accepts in ``?status=``.
LIST_STATUS_FILTERS = (
    StatusChoices.FAILED,
    StatusChoices.WARNING,
    StatusChoices.RECOVERING,
    StatusChoices.PASSED,
    StatusChoices.UNKNOWN,
)

#: ``?disabled=`` values: ``1`` keeps only disabled checks, ``0`` only enabled.
LIST_DISABLED_FILTERS = {"1": True, "0": False}

#: A UTF-16 surrogate code point; in a decoded ``str`` it is always unpaired.
LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")

#: Status line buckets on the dashboard, in display order.
STATUS_LINE_BUCKETS = (
    StatusChoices.FAILED,
    StatusChoices.WARNING,
    StatusChoices.RECOVERING,
    StatusChoices.PASSED,
    StatusChoices.UNKNOWN,
)


def _status_line(services):
    """Count enabled checks per status and disabled checks for the dashboard.

    Uses the statuses :func:`_project_service_statuses` already computed, so
    it issues no query. Disabled checks are counted on their own, because a
    stale red sample of a switched-off check is not a current problem.
    ``static/js/status-line.js`` applies the same rule to the cards after they
    are replaced in place.

    Returns:
        A dict with ``buckets`` (``status`` and ``count`` for every entry of
        :data:`STATUS_LINE_BUCKETS`) and ``disabled`` (the disabled count).
    """
    counts = dict.fromkeys(STATUS_LINE_BUCKETS, 0)
    disabled = 0
    for service in services:
        for check in service.healthcheck_set.all():
            if check.disabled:
                disabled += 1
            else:
                counts[check.get_status()] += 1
    return {
        "buckets": [
            {"status": status, "count": count} for status, count in counts.items()
        ],
        "disabled": disabled,
    }


def _result_data_json(data):
    """Return a stored result payload as indented JSON for the detail page.

    Only ``Result.data`` goes through here, never ``HealthCheck.data``: the
    check configuration may carry password references. Non-ASCII text stays
    readable; lone surrogates (valid as ``\\ud800`` escapes in stored JSON,
    but not encodable as UTF-8) stay escaped so the page can be served.
    Numbers that decoded to infinity or NaN are shown as ``Infinity`` and
    ``NaN``, the decoded value, rather than replaced.
    """
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    return LONE_SURROGATE.sub(lambda match: f"\\u{ord(match.group()):04x}", text)


@nyxboard_login_required
def healthcheck_list(request):
    """Display health checks, optionally filtered by status and disabled flag.

    ``?status=`` takes one of :data:`LIST_STATUS_FILTERS` and ``?disabled=``
    ``1`` or ``0``; any other value is ignored. Filtering runs in Python over
    the prefetched recent results, so it adds no query.
    """
    status_filter = request.GET.get("status")
    if status_filter not in LIST_STATUS_FILTERS:
        status_filter = None
    disabled_filter = LIST_DISABLED_FILTERS.get(request.GET.get("disabled", ""))
    health_checks = list(_checks_with_recent_results().select_related("service"))
    for check in health_checks:
        check.dashboard_status = check.get_status()
    if status_filter is not None:
        health_checks = [
            check for check in health_checks if check.dashboard_status == status_filter
        ]
    if disabled_filter is not None:
        health_checks = [
            check for check in health_checks if check.disabled == disabled_filter
        ]
    return render(
        request,
        "nyxboard/healthcheck_list.html",
        {
            "health_checks": health_checks,
            "status_filter": status_filter,
            "disabled_filter": disabled_filter,
            "filtered": status_filter is not None or disabled_filter is not None,
        },
    )


#: Results shown per page on the check detail page.
DETAIL_RESULT_PAGE = 10


def _detail_before(health_check, raw, *, using):
    """Return ``(created_at, id)`` of the ``?before=`` anchor, or ``None``.

    Only a result of this check is a valid anchor; anything else (no value,
    not a number, another check's result, a deleted result) shows the newest
    page instead.
    """
    try:
        before_id = int(raw)
    except (TypeError, ValueError):
        return None
    return (
        health_check.results.using(using)
        .filter(id=before_id)
        .values_list("created_at", "id")
        .first()
    )


def _failure_facts(state):
    """Return the failure facts shown on the detail page.

    ``state`` is the ``(failure_count, first_failure_at, last_notified_at,
    last_immediate_at)`` tuple of the check's notification state row, or
    ``None`` when the check has never failed and has no row. An OK sample
    resets all of them to zero; a warning sample that goes to the digest sets
    ``first_failure_at`` without counting a failure or alerting.

    The last alert attempt is the later of the reminder-cadence stamp
    (``last_notified_at``) and the immediate-alert stamp
    (``last_immediate_at``). Both are written when the agent decides to
    alert, before delivery, so a failed send counts too.
    """
    failure_count, first_failure_at, last_notified_at, last_immediate_at = state or (
        0,
        0,
        0,
        0,
    )
    return {
        "failing_since": _format_epoch(first_failure_at),
        "failure_count": failure_count,
        "last_alert": _format_epoch(max(last_notified_at, last_immediate_at)),
    }


def _render_healthcheck_detail(request, check_id, *, conflict=None, page_path=None):
    """Render the detail page, newest results or the page before ``?before=``.

    ``page_path`` is the validated same-site path the page's forms return to;
    it defaults to the current request path. Its ``before`` parameter selects
    the result page, so a conflict answered from a POST keeps the page the
    form was submitted from.

    The check, its result page, the newest results for the status, and the
    notification state are read in one transaction, so the page shows one
    snapshot. Only ``Result.data`` is rendered; ``HealthCheck.data`` may carry
    password references and never reaches the template.
    """
    if page_path is None:
        page_path = request.get_full_path()
    before_raw = QueryDict(urlsplit(page_path).query).get("before")
    alias = HealthCheck.objects.db
    with transaction.atomic(using=alias):
        health_check = get_object_or_404(
            HealthCheck.objects.using(alias).select_related("service"), id=check_id
        )
        ordered = health_check.results.using(alias).order_by(*RECENT_RESULT_ORDERING)
        before = _detail_before(health_check, before_raw, using=alias)
        page = ordered
        if before is not None:
            created_at, result_id = before
            page = ordered.filter(
                Q(created_at__lt=created_at)
                | Q(created_at=created_at, id__lt=result_id)
            )
        results = list(page[: DETAIL_RESULT_PAGE + 1])
        newest = (
            results[:STATUS_RESULT_LIMIT]
            if before is None
            else list(ordered[:STATUS_RESULT_LIMIT])
        )
        # Checks that have never failed may have no notification state row.
        state = (
            CheckNotificationState.objects.using(alias)
            .filter(health_check_id=check_id)
            .values_list(
                "held_since",
                "failure_count",
                "first_failure_at",
                "last_notified_at",
                "last_immediate_at",
            )
            .first()
        )

    has_older = len(results) > DETAIL_RESULT_PAGE
    results = results[:DETAIL_RESULT_PAGE]
    health_check.recent_results = newest
    status = health_check.get_status()
    for result in results:
        result.site_connectivity_badge = _site_connectivity_badge(result)
        result.data_json = _result_data_json(result.data)

    # ``held_since`` alone does not mean the alert is held: it stays non-zero
    # after the hold budget is exhausted and after a stale-snapshot bypass, and
    # it is deliberately carried through a maintenance-suppressed sample. Only
    # the newest stored sample knows whether its own notification was deferred.
    alert_held = bool(newest) and _site_connectivity_badge(newest[0]) == "held"

    return render(
        request,
        "nyxboard/healthcheck_detail.html",
        {
            "health_check": health_check,
            "status": status,
            "results": results,
            "paged": before is not None,
            "older_before": results[-1].id if has_older else None,
            "held_since": _format_epoch(state[0] if state else 0),
            **_failure_facts(state[1:] if state else None),
            "alert_held": alert_held,
            "next_check": _format_epoch(health_check.next_check_time),
            "definition_revision": check_definition_revision(health_check),
            "conflict": conflict,
            "page_path": page_path,
        },
        status=409 if conflict else 200,
    )


@nyxboard_login_required
def healthcheck_detail(request, check_id):
    """Display a health check, its failure state and a page of its results.

    ``?before=<result id>`` pages to the results older than that result, in
    :data:`RECENT_RESULT_ORDERING`.
    """
    return _render_healthcheck_detail(request, check_id)


@nyxboard_login_required
def healthcheck_create(request, service_id=None):
    """
    Create a new health check, optionally linked to a specific service.
    """
    initial = {}
    service = None

    if service_id:
        service = get_object_or_404(Service, id=service_id)
        initial["service"] = service

    # Get check type from query parameter, default to HTTP
    check_type = request.GET.get("type", CheckType.HTTP)
    # Use generic form as fallback to preserve check_type and data for unmapped types (legacy types)
    FormClass = FORM_CLASSES.get(check_type, GenericHealthCheckForm)

    # Pass check_type in initial data to preserve it (important for JSON-HTTP and unmapped types)
    initial["check_type"] = check_type

    if request.method == "POST":
        form = FormClass(request.POST)
        if form.is_valid():
            health_check = form.save()
            return redirect("nyxboard:healthcheck_detail", check_id=health_check.id)
    else:
        form = FormClass(initial=initial)

    # Select template based on check type
    template_map = {
        CheckType.HTTP: "nyxboard/healthcheck_form_http.html",
        CheckType.JSON_HTTP: "nyxboard/healthcheck_form_http.html",
        CheckType.DNS: "nyxboard/healthcheck_form_dns.html",
        CheckType.TCP: "nyxboard/healthcheck_form_tcp.html",
        CheckType.PING: "nyxboard/healthcheck_form_ping.html",
        CheckType.SMTP: "nyxboard/healthcheck_form_smtp.html",
        CheckType.IMAP: "nyxboard/healthcheck_form_imap.html",
        CheckType.JSON_METRICS: "nyxboard/healthcheck_form_json_metrics.html",
    }
    template_name = template_map.get(check_type, "nyxboard/healthcheck_form.html")

    return render(
        request,
        template_name,
        {
            "form": form,
            "service": service,
            "action": "Create",
            "check_type": check_type,
            "form_title": "Health Check",
            "back_url": reverse("nyxboard:service_detail", args=[service.id])
            if service
            else reverse("nyxboard:healthcheck_list"),
            "warnings": getattr(form, "warnings", []),
        },
    )


def _quick_toggle(health_check, submitted_revision, *, disabled=None):
    """Compare the signed definition and make exactly one narrow update."""
    current = check_definition_revision(health_check)
    if not submitted_revision or not constant_time_compare(submitted_revision, current):
        return False
    definition = {name: getattr(health_check, name) for name in DEFINITION_FIELDS}
    try:
        candidates = current_definition_rows(health_check, definition)
    except DefinitionConflict:
        return False
    if disabled is not None:
        return bool(candidates.update(disabled=disabled))
    return bool(
        candidates.update(
            disabled=~F("disabled"),
            next_check_time=Case(
                When(disabled=False, then=int(time())),
                default=F("next_check_time"),
                output_field=PositiveIntegerField(),
            ),
        )
    )


@nyxboard_login_required
def healthcheck_update(request, check_id):
    """
    Update an existing health check.
    """
    deleted = False
    health_check = HealthCheck.objects.filter(id=check_id).first()
    if health_check is None:
        if request.method != "POST" or "name" not in request.POST:
            get_object_or_404(HealthCheck, id=check_id)
        deleted = True
        health_check = HealthCheck(
            id=check_id, check_type=request.POST.get("check_type", CheckType.HTTP)
        )

    # Get the appropriate form class based on the check type
    # Use generic form as fallback to preserve check_type and data for unmapped types (legacy types)
    FormClass = FORM_CLASSES.get(health_check.check_type, GenericHealthCheckForm)

    if request.method == "POST":
        # Check if this is a quick-toggle of the disabled flag from the card
        if "disabled" in request.POST and "name" not in request.POST:
            if not _quick_toggle(
                health_check,
                request.POST.get("definition_revision"),
                disabled=request.POST.get("disabled") == "1",
            ):
                return _card_response(request, check_id, conflict=True)

            # Redirect back to the referring page when it is on this host;
            # an external or missing referrer falls back to the dashboard.
            referer = request.META.get("HTTP_REFERER")
            if referer and url_has_allowed_host_and_scheme(
                referer,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(referer)
            return redirect("nyxboard:dashboard")

        # Normal form submission
        form = FormClass(request.POST, instance=health_check, require_revision=True)
        valid = form.is_valid()
        if deleted:
            form.add_error(None, EDIT_CONFLICT)
        elif valid:
            try:
                form.save()
            except DefinitionConflict:
                form.add_error(None, EDIT_CONFLICT)
            else:
                return redirect("nyxboard:healthcheck_detail", check_id=health_check.id)
    else:
        form = FormClass(instance=health_check, require_revision=True)

    # Select template based on check type
    template_map = {
        CheckType.HTTP: "nyxboard/healthcheck_form_http.html",
        CheckType.JSON_HTTP: "nyxboard/healthcheck_form_http.html",
        CheckType.DNS: "nyxboard/healthcheck_form_dns.html",
        CheckType.TCP: "nyxboard/healthcheck_form_tcp.html",
        CheckType.PING: "nyxboard/healthcheck_form_ping.html",
        CheckType.SMTP: "nyxboard/healthcheck_form_smtp.html",
        CheckType.IMAP: "nyxboard/healthcheck_form_imap.html",
        CheckType.JSON_METRICS: "nyxboard/healthcheck_form_json_metrics.html",
    }
    template_name = template_map.get(
        health_check.check_type, "nyxboard/healthcheck_form.html"
    )

    return render(
        request,
        template_name,
        {
            "form": form,
            "health_check": health_check,
            "action": "Update",
            "check_type": health_check.check_type,
            "form_title": "Health Check",
            "back_url": reverse("nyxboard:healthcheck_detail", args=[health_check.id]),
            "warnings": getattr(form, "warnings", []),
        },
    )


@nyxboard_login_required
@require_http_methods(["GET", "HEAD", "POST"])
def healthcheck_delete(request, check_id):
    """
    Delete a health check.
    """
    conflict = False
    if request.method == "POST":
        health_check, deleted, _ = delete_confirmed(
            HealthCheck, check_id, request.POST.get("definition_revision")
        )
        if deleted:
            return redirect(
                "nyxboard:service_detail", service_id=health_check.service_id
            )
        conflict = True
    else:
        health_check = get_object_or_404(HealthCheck, id=check_id)
    return render(
        request,
        "nyxboard/healthcheck_confirm_delete.html",
        {
            "health_check": health_check,
            "definition_revision": deletion_revision(health_check),
            "conflict": DELETE_CONFLICT if conflict else None,
        },
        status=409 if conflict else 200,
    )


def _card_response(request, check_id, *, conflict=False):
    """Materialize the small card projection in one SQLite read snapshot.

    Mutations have already committed. Evaluate bounded result inputs inside
    the read transaction; rendering and response work retain no writer lock.
    """
    alias = HealthCheck.objects.db
    with transaction.atomic(using=alias):
        health_check = get_object_or_404(
            _checks_with_recent_results(using=alias).select_related("service"),
            pk=check_id,
        )
        last_result = (
            health_check.recent_results[0] if health_check.recent_results else None
        )
        check_mode = _check_mode(health_check, time())
    template_name = "nyxboard/partials/healthcheck-card.html"
    if "healthcheck.html" in request.headers.get("HX-Request-URL", ""):
        template_name = "nyxboard/partials/healthcheck.html"
    return render(
        request,
        template_name,
        {
            "check": health_check,
            "check_mode": check_mode,
            "last_result": last_result,
            "theme": request.session.get("theme", "light"),
            "conflict": EDIT_CONFLICT if conflict else None,
        },
        status=409 if conflict else 200,
    )


@nyxboard_login_required
def healthcheck_update_status(request, check_id):
    return _card_response(request, check_id)


def _page_action_target(request, check_id):
    """Return where a plain form POST from a page goes back to, or ``None``.

    The card's htmx requests get the card partial back. A plain form POST
    (no ``HX-Request`` header) that names a ``next`` target is answered with
    a redirect instead: to ``next`` when it is a relative path on this site,
    otherwise to the check's detail page. Absolute URLs, scheme-relative
    ``//host`` targets and anything else off-site are never followed.
    A POST without ``next`` keeps the card response, as before.
    """
    if request.headers.get("HX-Request") == "true" or "next" not in request.POST:
        return None
    target = request.POST["next"]
    if target.startswith("/") and url_has_allowed_host_and_scheme(
        target, allowed_hosts=set(), require_https=request.is_secure()
    ):
        return target
    return reverse("nyxboard:healthcheck_detail", args=[check_id])


@nyxboard_login_required
def healthcheck_trigger(request, check_id):
    if request.method != "POST":
        return redirect("nyxboard:dashboard")
    health_check = get_object_or_404(HealthCheck, pk=check_id)
    # Scheduling must not overwrite an active lease or configuration.
    HealthCheck.objects.filter(pk=health_check.pk).update(next_check_time=int(time()))
    target = _page_action_target(request, check_id)
    if target is not None:
        return redirect(target)
    return _card_response(request, check_id)


@nyxboard_login_required
def healthcheck_toggle_disabled(request, check_id):
    if request.method != "POST":
        return redirect("nyxboard:dashboard")
    health_check = get_object_or_404(HealthCheck, pk=check_id)
    changed = _quick_toggle(health_check, request.POST.get("definition_revision"))
    target = _page_action_target(request, check_id)
    if target is None:
        return _card_response(request, check_id, conflict=not changed)
    if not changed:
        # A stale definition is refused: show the page the form came from
        # (its result page and return target included) with 409.
        return _render_healthcheck_detail(
            request, check_id, conflict=EDIT_CONFLICT, page_path=target
        )
    return redirect(target)


THEME_BODY_LIMIT = 4096


def _unique_json_object(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("duplicate JSON member")
        data[key] = value
    return data


@nyxboard_login_required(json=True)
@require_POST
def set_theme(request):
    """
    Set the theme preference in the session.
    """
    try:
        body = request.read(THEME_BODY_LIMIT + 1)
        if len(body) > THEME_BODY_LIMIT:
            raise ValueError("theme body too large")
        data = json.loads(body, object_pairs_hook=_unique_json_object)
        if not isinstance(data, dict) or data.get("theme") not in ("light", "dark"):
            return JsonResponse(
                {"status": "error", "message": "Theme must be light or dark"},
                status=400,
            )
        theme = data["theme"]
        if theme == "light":
            if "theme" in request.session:
                del request.session["theme"]
        else:
            request.session["theme"] = theme
        return JsonResponse({"status": "success", "theme": theme})
    except (ValueError, UnicodeDecodeError, RecursionError):
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)
