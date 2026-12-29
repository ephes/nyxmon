"""An edit that changes only the name must not change how the check runs.

Each test opens the edit page, submits what a browser would send for it with a
new name, and compares what the agent reads afterwards.
"""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from nyxboard.models import HealthCheck, Service
from nyxmon.domain import CheckType

pytestmark = pytest.mark.django_db

#: Options of every check type that no form shows.
SHARED = {
    "notification_policy": {"consecutive_failures": 4},
    "notification_suppression": {"url": "https://backup.invalid/status"},
    "site_dependency": "internet",
    "max_runtime_seconds": 90,
}
RULE = {"path": "$.queue", "op": "<", "value": 100, "severity": "warning"}
MAIL = {"host": "mail.example.com", "verify": True, "username": "monitor"}
MAIL |= {"password": "synthetic", "timeout": 30.0, "retries": 2, "retry_delay": 5.0}

CONFIGS = {
    # The canonical-redirect check of docs/configuration.md.
    CheckType.HTTP: {
        "follow_redirects": False,
        "expected_status": 301,
        "expected_location": "https://example.com/probe/",
        "retries": 3,
    },
    CheckType.JSON_HTTP: {"timeout": 5, "retry_status_codes": [502]},
    CheckType.TCP: {
        "host": "mail.example.com",
        "port": 443,
        "tls_mode": "implicit",
        "connect_timeout": 10.0,
        "tls_handshake_timeout": 10.0,
        "retries": 1,
        "retry_delay": 0.0,
        "check_cert_expiry": True,
        "min_cert_days": 21,
        "verify": True,
    },
    CheckType.PING: {"timeout": 5.0, "count": 3, "interval": 1.0},
    CheckType.DNS: {
        "expected_ips": ["192.0.2.1"],
        "query_type": "A",
        "timeout": 5.0,
        "dns_server": "192.0.2.53",
    },
    CheckType.SMTP: {
        **MAIL,
        "port": 587,
        "tls": "starttls",
        "from_addr": "monitor@example.com",
        "to_addr": "test@example.com",
        "subject_prefix": "[nyxmon]",
    },
    CheckType.IMAP: {
        **MAIL,
        "port": 993,
        "tls_mode": "implicit",
        "folder": "INBOX",
        "search_subject": "[nyxmon]",
        "max_age_minutes": 30,
        "delete_after_check": True,
        "no_recent_message_severity": "warning",
    },
    CheckType.JSON_METRICS: {
        "url": "https://example.com",
        "timeout": 10.0,
        "retries": 1,
        "retry_delay": 2.0,
        "checks": [RULE],
        "max_body_bytes": 4096,
    },
}


@pytest.fixture
def service():
    return Service.objects.create(name="Fleet")


def browser_fields(html):
    """Return what a browser submits for the page's edit form."""
    form = BeautifulSoup(html, "html.parser").select_one("main form")
    fields = {}
    for item in form.select("input[name], textarea[name], select[name]"):
        if item.name == "select":
            options = item.select("option")
            chosen = [option for option in options if option.has_attr("selected")]
            fields[item["name"]] = (chosen or options)[0]["value"]
        elif item.name == "textarea":
            fields[item["name"]] = item.get_text().removeprefix("\n")
        elif item.get("type") != "checkbox":
            fields[item["name"]] = item.get("value", "")
        elif item.has_attr("checked"):
            fields[item["name"]] = item.get("value", "on")
    return fields


def rename_in_browser(client, check):
    url = reverse("nyxboard:healthcheck_update", args=[check.pk])
    fields = browser_fields(client.get(url).content)
    response = client.post(url, {**fields, "name": "Renamed"})
    assert response.status_code == 302, response.context["form"].errors
    check.refresh_from_db()
    assert check.name == "Renamed"


@pytest.mark.parametrize("check_type", list(CONFIGS), ids=str)
def test_rename_keeps_every_agent_option(client, service, check_type):
    data = {**CONFIGS[check_type], **SHARED}
    url = data.get("host", "https://example.com")
    if check_type in (CheckType.DNS, CheckType.PING):
        url = "example.com"
    check = HealthCheck.objects.create(
        service=service, name="api", check_type=check_type, url=url, data=data
    )

    rename_in_browser(client, check)

    assert check.data == data
    assert check.url == url


@pytest.mark.parametrize("interval,label", [(120, "2 minutes"), (45, "45 seconds")])
@pytest.mark.parametrize("check_type", [CheckType.HTTP, "custom"])
def test_rename_keeps_an_interval_outside_the_list(
    client, service, check_type, interval, label
):
    check = HealthCheck.objects.create(
        service=service,
        name="api",
        check_type=check_type,
        url="https://example.com",
        check_interval=interval,
        next_check_time=4_000_000_000,
    )
    page = client.get(reverse("nyxboard:healthcheck_update", args=[check.pk])).content
    selected = BeautifulSoup(page, "html.parser").select_one(
        "select[name=check_interval] option[selected]"
    )
    assert selected.get_text() == label

    rename_in_browser(client, check)

    assert check.check_interval == interval
    assert check.next_check_time == 4_000_000_000  # an unchanged schedule stays


def test_an_unlisted_interval_is_offered_only_where_it_is_stored(client, service):
    check = HealthCheck.objects.create(
        service=service, name="api", url="https://example.com", check_interval=300
    )
    url = reverse("nyxboard:healthcheck_update", args=[check.pk])
    fields = browser_fields(client.get(url).content)

    response = client.post(url, {**fields, "check_interval": 120})

    assert response.status_code == 200
    assert "check_interval" in response.context["form"].errors
