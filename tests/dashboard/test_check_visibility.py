"""Readable result data, disabled badges, list filters and the status line."""

import json
from datetime import datetime, timezone

import pytest
from bs4 import BeautifulSoup
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from nyxboard.models import HealthCheck, Result, Service, StatusChoices
from nyxmon.domain import ResultStatus

pytestmark = pytest.mark.django_db

NEXT_CHECK = int(datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def service():
    return Service.objects.create(name="Fleet")


def make_check(service, name, statuses=(), *, disabled=False, **kwargs):
    check = HealthCheck.objects.create(
        service=service,
        name=name,
        url="https://example.com",
        disabled=disabled,
        **kwargs,
    )
    for status in statuses:
        Result.objects.create(health_check=check, status=status, data={})
    return check


@pytest.fixture
def fleet(service):
    return {
        "red": make_check(service, "red", [ResultStatus.ERROR]),
        "yellow": make_check(service, "yellow", [ResultStatus.WARNING]),
        "green": make_check(service, "green", [ResultStatus.OK]),
        "off-red": make_check(service, "off-red", [ResultStatus.ERROR], disabled=True),
        "off-green": make_check(service, "off-green", [ResultStatus.OK], disabled=True),
    }


def listed_names(response):
    return [check.name for check in response.context["health_checks"]]


def test_detail_renders_result_data_as_indented_json(client, service):
    check = make_check(
        service,
        "api",
        check_interval=300,
        next_check_time=NEXT_CHECK,
        data={"password": "check-config-secret"},
    )
    Result.objects.create(
        health_check=check,
        status=ResultStatus.ERROR,
        data={"error": "<timeout>", "ok": False, "detail": None, "codes": [1]},
    )

    response = client.get(
        reverse("nyxboard:healthcheck_detail", kwargs={"check_id": check.id})
    )

    soup = BeautifulSoup(response.content, "html.parser")
    payload = soup.select_one("pre.result-data").get_text()
    assert payload == (
        "{\n"
        '  "codes": [\n    1\n  ],\n'
        '  "detail": null,\n'
        '  "error": "<timeout>",\n'
        '  "ok": false\n'
        "}"
    )
    # The markup is escaped, and the Python repr is gone.
    assert b"&lt;timeout&gt;" in response.content
    assert b"'error'" not in response.content
    # Only result data is shown; the check configuration never is.
    assert b"check-config-secret" not in response.content
    facts = {
        dt.get_text(): dt.find_next_sibling("dd").get_text()
        for dt in soup.select(".health-check-facts dt")
    }
    assert facts == {
        "Check interval": "300s",
        "Disabled": "No",
        "Next check": "Dec 10, 09:30 UTC",
        "Failing since": "Not failing",
        "Consecutive failures": "0",
        "Last alert attempt": "None in this incident",
    }
    assert not soup.select(".disabled-badge")


def test_detail_marks_disabled_unscheduled_check(client, service):
    check = make_check(service, "off", disabled=True, next_check_time=0)

    response = client.get(
        reverse("nyxboard:healthcheck_detail", kwargs={"check_id": check.id})
    )

    soup = BeautifulSoup(response.content, "html.parser")
    assert soup.select_one(".health-check-info .disabled-badge").get_text() == (
        "Disabled"
    )
    facts = [dd.get_text() for dd in soup.select(".health-check-facts dd")]
    assert facts[1:3] == ["Yes", "Not scheduled"]


@pytest.mark.parametrize("route", ["healthcheck_list", "service_detail"])
def test_lists_badge_only_disabled_checks(client, service, fleet, route):
    url = reverse(
        f"nyxboard:{route}", args=[service.pk] if route == "service_detail" else []
    )
    soup = BeautifulSoup(client.get(url).content, "html.parser")
    badged = {
        card.select_one(".health-check-name").get_text().split(" (")[0]
        for card in soup.select("li.list-card")
        if card.select_one(".disabled-badge")
    }
    assert badged == {"off-red", "off-green"}


@pytest.mark.parametrize(
    "query,expected",
    [
        ("", ["red", "yellow", "green", "off-red", "off-green"]),
        ("?status=failed", ["red", "off-red"]),
        ("?status=warning", ["yellow"]),
        ("?status=passed&disabled=0", ["green"]),
        ("?disabled=1", ["off-red", "off-green"]),
        ("?status=failed&disabled=1", ["off-red"]),
        # Unknown values are ignored instead of hiding every check.
        (
            "?status=bogus&disabled=yes",
            ["red", "yellow", "green", "off-red", "off-green"],
        ),
    ],
)
def test_list_filters_by_status_and_disabled(client, fleet, query, expected):
    response = client.get(reverse("nyxboard:healthcheck_list") + query)
    assert response.status_code == 200
    assert listed_names(response) == expected


def test_list_filters_add_no_query(client, fleet):
    url = reverse("nyxboard:healthcheck_list")
    with CaptureQueriesContext(connection) as unfiltered:
        client.get(url)
    with CaptureQueriesContext(connection) as filtered:
        client.get(url + "?status=failed&disabled=0")
    assert len(filtered) == len(unfiltered)


def test_empty_filter_result_says_so(client, fleet):
    response = client.get(reverse("nyxboard:healthcheck_list") + "?status=unknown")
    assert listed_names(response) == []
    assert b"No health checks match this filter." in response.content
    assert b"Start by creating" not in response.content


def test_dashboard_status_line_counts_enabled_checks(client, fleet):
    response = client.get(reverse("nyxboard:dashboard"))

    soup = BeautifulSoup(response.content, "html.parser")
    items = {
        item.get_text(): item["href"]
        for item in soup.select(".status-line .status-line-item")
    }
    base = reverse("nyxboard:healthcheck_list")
    assert items == {
        "1 Failed": f"{base}?status=failed&disabled=0",
        "1 Warning": f"{base}?status=warning&disabled=0",
        "0 Recovering": f"{base}?status=recovering&disabled=0",
        "1 Passed": f"{base}?status=passed&disabled=0",
        "0 Unknown": f"{base}?status=unknown&disabled=0",
        "2 Disabled": f"{base}?disabled=1",
    }
    # Every link lists exactly the checks it counted.
    for label, href in items.items():
        count = int(label.split()[0])
        assert len(client.get(href).context["health_checks"]) == count


def test_dashboard_has_one_services_overview_heading(client, fleet):
    content = client.get(reverse("nyxboard:dashboard")).content
    assert content.count(b"Services Overview") == 0
    soup = BeautifulSoup(content, "html.parser")
    assert [h.get_text() for h in soup.select("h2, h3")][:2] == [
        "Dashboard",
        "Services",
    ]


def test_dashboard_without_checks_shows_zero_counts(client, service):
    soup = BeautifulSoup(
        client.get(reverse("nyxboard:dashboard")).content, "html.parser"
    )
    counts = [
        item.select_one(".status-line-count").get_text()
        for item in soup.select(".status-line .status-line-item")
    ]
    assert counts == ["0"] * 6


def test_detail_keeps_lone_surrogates_escaped(client, service):
    check = make_check(service, "api")
    Result.objects.create(
        health_check=check,
        status=ResultStatus.OK,
        data={"text": "Grüße \ud800 end", "\udfff": 1},
    )

    response = client.get(
        reverse("nyxboard:healthcheck_detail", kwargs={"check_id": check.id})
    )

    assert response.status_code == 200
    soup = BeautifulSoup(response.content, "html.parser")
    payload = soup.select_one("pre.result-data").get_text()
    assert payload == '{\n  "text": "Grüße \\ud800 end",\n  "\\udfff": 1\n}'
    assert json.loads(payload) == {"text": "Grüße \ud800 end", "\udfff": 1}


@pytest.mark.parametrize(
    "enabled,disabled,expected",
    [
        # A switched-off check's stale red sample is not a current problem ...
        ([ResultStatus.OK], [ResultStatus.ERROR], StatusChoices.PASSED),
        # ... nor is its empty history once retention removed the last sample.
        ([ResultStatus.OK], [], StatusChoices.PASSED),
        ([ResultStatus.ERROR], [ResultStatus.OK], StatusChoices.FAILED),
        (None, [ResultStatus.OK], StatusChoices.UNKNOWN),
    ],
    ids=["stale-red", "no-results", "enabled-red", "only-disabled"],
)
def test_service_status_ignores_disabled_checks(
    client, service, enabled, disabled, expected
):
    if enabled is not None:
        make_check(service, "on", enabled)
    make_check(service, "off", disabled, disabled=True)

    assert service.get_status() == expected
    response = client.get(reverse("nyxboard:dashboard"))
    soup = BeautifulSoup(response.content, "html.parser")
    cards = soup.select("service-card")
    assert len(cards) == 2  # overview card and check group
    assert {card["service-status"] for card in cards} == {expected}


def test_result_times_name_their_timezone(client, service):
    """The countdown next to them runs in the browser's zone, results in UTC."""
    check = make_check(service, "api", [ResultStatus.OK])
    Result.objects.filter(health_check=check).update(
        created_at=datetime(2026, 12, 9, 23, 5, 7, tzinfo=timezone.utc)
    )

    card = client.get(reverse("nyxboard:healthcheck_update_status", args=[check.pk]))
    detail = client.get(reverse("nyxboard:healthcheck_detail", args=[check.pk]))

    def text(response, selector):
        soup = BeautifulSoup(response.content, "html.parser")
        return soup.select_one(selector).get_text(strip=True)

    assert text(card, ".check-result-info") == "Dec 9, 23:05 UTC"
    assert text(detail, ".result-date") == "Dec 9, 2026, 23:05:07 UTC"
