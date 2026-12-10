"""Check detail page: failure facts, page actions and older results."""

from datetime import datetime, timedelta, timezone
from time import time

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from nyxboard.forms import EDIT_CONFLICT, check_definition_revision
from nyxboard.models import CheckNotificationState, HealthCheck, Result, Service
from nyxmon.domain import ResultStatus

pytestmark = pytest.mark.django_db

FIRST_FAILURE = int(datetime(2026, 12, 9, 22, 5, tzinfo=timezone.utc).timestamp())
LAST_ALERT = int(datetime(2026, 12, 10, 7, 40, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def check():
    service = Service.objects.create(name="Fleet")
    return HealthCheck.objects.create(
        service=service,
        name="api",
        url="https://example.com",
        check_interval=300,
        next_check_time=9000,
        data={"password": "check-config-secret"},
    )


def detail_url(check, **query):
    url = reverse("nyxboard:healthcheck_detail", kwargs={"check_id": check.id})
    if query:
        url += "?" + "&".join(f"{key}={value}" for key, value in query.items())
    return url


def facts(response):
    soup = BeautifulSoup(response.content, "html.parser")
    return {
        dt.get_text(): dt.find_next_sibling("dd").get_text()
        for dt in soup.select(".health-check-facts dt")
    }


# --------------------------------------------------------------------------
# Failure facts
# --------------------------------------------------------------------------


def test_failure_facts_from_notification_state(client, check):
    CheckNotificationState.objects.create(
        health_check=check,
        failure_count=4,
        first_failure_at=FIRST_FAILURE,
        last_notified_at=LAST_ALERT,
    )
    response = client.get(detail_url(check))
    shown = facts(response)
    assert shown["Failing since"] == "Dec 9, 22:05 UTC"
    assert shown["Consecutive failures"] == "4"
    assert shown["Last alert attempt"] == "Dec 10, 07:40 UTC"
    # The check configuration is never rendered.
    assert b"check-config-secret" not in response.content


def test_immediate_alert_stamp_is_shown_separately(client, check):
    # A maintenance-suppressed sample clears the incident but keeps the
    # immediate-alert cooldown stamp; both are shown as stored.
    CheckNotificationState.objects.create(
        health_check=check, last_immediate_at=LAST_ALERT
    )
    shown = facts(client.get(detail_url(check)))
    assert shown["Failing since"] == "Not failing"
    assert shown["Last alert attempt"] == "None in this incident"
    assert shown["Last immediate alert attempt"] == "Dec 10, 07:40 UTC"


def test_failure_facts_before_the_first_alert(client, check):
    # A warning incident sets first_failure_at without counting failures.
    CheckNotificationState.objects.create(
        health_check=check, failure_count=0, first_failure_at=FIRST_FAILURE
    )
    shown = facts(client.get(detail_url(check)))
    assert shown["Failing since"] == "Dec 9, 22:05 UTC"
    assert shown["Consecutive failures"] == "0"
    assert shown["Last alert attempt"] == "None in this incident"


def test_failure_facts_without_state_row(client, check):
    shown = facts(client.get(detail_url(check)))
    assert shown["Failing since"] == "Not failing"
    assert shown["Consecutive failures"] == "0"
    assert shown["Last alert attempt"] == "None in this incident"
    assert "Last immediate alert attempt" not in shown


# --------------------------------------------------------------------------
# Run now / enable / disable from the detail page
# --------------------------------------------------------------------------


def test_detail_page_offers_plain_form_actions(client, check):
    response = client.get(detail_url(check, before=""))
    soup = BeautifulSoup(response.content, "html.parser")
    trigger, toggle = soup.select("form.detail-action-form")
    assert trigger["action"] == reverse(
        "nyxboard:healthcheck_trigger", kwargs={"check_id": check.id}
    )
    assert not trigger.has_attr("hx-post")
    assert trigger.select_one("input[name=next]")["value"] == detail_url(
        check, before=""
    )
    assert toggle.select_one("input[name=definition_revision]")["value"] == (
        check_definition_revision(check)
    )
    assert toggle.select_one("button").get_text() == "Disable"


def test_disabled_check_offers_enable_but_no_run(client, check):
    HealthCheck.objects.filter(pk=check.pk).update(disabled=True)
    soup = BeautifulSoup(client.get(detail_url(check)).content, "html.parser")
    (toggle,) = soup.select("form.detail-action-form")
    assert toggle.select_one("button").get_text() == "Enable"


def test_plain_trigger_redirects_to_next_and_schedules(client, check):
    before = int(time())
    response = client.post(
        reverse("nyxboard:healthcheck_trigger", kwargs={"check_id": check.id}),
        {"next": detail_url(check, before=7)},
    )
    assert response.status_code == 302
    assert response["Location"] == detail_url(check, before=7)
    check.refresh_from_db()
    assert before <= check.next_check_time <= int(time())


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/",
        "//evil.example/",
        "/\\evil.example/",
        "javascript:alert(1)",
        "relative/path",
        "",
    ],
)
def test_plain_action_never_redirects_off_site(client, check, target):
    response = client.post(
        reverse("nyxboard:healthcheck_trigger", kwargs={"check_id": check.id}),
        {"next": target},
    )
    assert response.status_code == 302
    assert response["Location"] == detail_url(check)


def test_htmx_trigger_keeps_card_response(client, check):
    response = client.post(
        reverse("nyxboard:healthcheck_trigger", kwargs={"check_id": check.id}),
        {"next": detail_url(check)},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert response.context["check"].pk == check.pk
    assert response.templates[0].name == "nyxboard/partials/healthcheck-card.html"


def test_plain_toggle_redirects_and_flips(client, check):
    response = client.post(
        reverse("nyxboard:healthcheck_toggle_disabled", kwargs={"check_id": check.id}),
        {
            "definition_revision": check_definition_revision(check),
            "next": detail_url(check),
        },
    )
    assert response.status_code == 302
    assert response["Location"] == detail_url(check)
    check.refresh_from_db()
    assert check.disabled is True


def test_plain_toggle_conflict_renders_detail_with_409(client, check):
    stale = check_definition_revision(check)
    HealthCheck.objects.filter(pk=check.pk).update(url="https://changed.example")
    response = client.post(
        reverse("nyxboard:healthcheck_toggle_disabled", kwargs={"check_id": check.id}),
        {"definition_revision": stale, "next": detail_url(check)},
    )
    assert response.status_code == 409
    check.refresh_from_db()
    assert check.disabled is False
    soup = BeautifulSoup(response.content, "html.parser")
    assert soup.select_one(".detail-conflict").get_text(strip=True) == EDIT_CONFLICT
    # The page carries the current revision, so a retry can succeed.
    toggle = soup.select("form.detail-action-form")[-1]
    assert toggle.select_one("input[name=definition_revision]")["value"] == (
        check_definition_revision(check)
    )
    assert b"check-config-secret" not in response.content


def test_conflict_keeps_return_target_and_result_page(client, check):
    newest_first = make_results(check, 15)
    page = detail_url(check, before=newest_first[9])
    stale = check_definition_revision(check)
    HealthCheck.objects.filter(pk=check.pk).update(url="https://changed.example")
    url = reverse("nyxboard:healthcheck_toggle_disabled", kwargs={"check_id": check.id})
    response = client.post(url, {"definition_revision": stale, "next": page})
    assert response.status_code == 409
    assert page_ids(response) == newest_first[10:]
    soup = BeautifulSoup(response.content, "html.parser")
    toggle = soup.select("form.detail-action-form")[-1]
    retry = {
        field["name"]: field["value"]
        for field in toggle.select("input[type=hidden]")
        if field["name"] != "csrfmiddlewaretoken"
    }
    assert retry["next"] == page
    # Submitting the refreshed form succeeds and returns to the same page.
    again = client.post(url, retry)
    assert again.status_code == 302
    assert again["Location"] == page
    check.refresh_from_db()
    assert check.disabled is True


# --------------------------------------------------------------------------
# Older results
# --------------------------------------------------------------------------


def make_results(check, count, *, tie_every=3):
    """Create results whose timestamps tie in groups, so ``id`` breaks ties."""
    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    ids = []
    for index in range(count):
        result = Result.objects.create(
            health_check=check, status=ResultStatus.OK, data={"n": index}
        )
        Result.objects.filter(pk=result.pk).update(
            created_at=base + timedelta(minutes=index // tie_every)
        )
        ids.append(result.pk)
    return list(reversed(ids))


def page_ids(response):
    return [result.id for result in response.context["results"]]


def test_older_results_page_through_in_recent_order(client, check):
    newest_first = make_results(check, 25)
    # A result of another check never anchors this page.
    other = HealthCheck.objects.create(service=check.service, name="other")
    foreign = Result.objects.create(health_check=other, status="ok", data={})

    first = client.get(detail_url(check))
    assert page_ids(first) == newest_first[:10]
    assert first.context["older_before"] == newest_first[9]
    assert b"Older results" in first.content

    second = client.get(detail_url(check, before=first.context["older_before"]))
    assert page_ids(second) == newest_first[10:20]
    assert second.context["paged"] is True
    assert b"Older Results" in second.content
    assert b"Newest results" in second.content

    third = client.get(detail_url(check, before=second.context["older_before"]))
    assert page_ids(third) == newest_first[20:]
    assert third.context["older_before"] is None

    last = client.get(detail_url(check, before=newest_first[-1]))
    assert page_ids(last) == []
    assert b"No older results." in last.content

    for anchor in ("x", "", foreign.pk, 10**9):
        assert (
            page_ids(client.get(detail_url(check, before=anchor)))
            == (newest_first[:10])
        )


def test_older_page_keeps_status_of_newest_results(client, check):
    make_results(check, 12)
    newest = Result.objects.create(
        health_check=check, status=ResultStatus.ERROR, data={}
    )
    Result.objects.filter(pk=newest.pk).update(
        created_at=datetime(2026, 12, 2, tzinfo=timezone.utc)
    )
    first = client.get(detail_url(check))
    older = client.get(detail_url(check, before=first.context["older_before"]))
    assert newest.pk not in page_ids(older)
    assert older.context["status"] == first.context["status"]
