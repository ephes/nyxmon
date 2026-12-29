"""The freshness probe separates a stopped monitor from a running web app."""

from datetime import datetime, timedelta, timezone

import pytest
from django.db import connection
from django.urls import reverse

from nyxboard import probes
from nyxboard.models import Result
from nyxmon.domain import ResultStatus

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)
URL = "/health/monitor/"


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(probes, "current_time", lambda: NOW)


@pytest.fixture
def scheduled_check(service_factory, healthcheck_factory):
    return healthcheck_factory(
        service_factory("Synthetic"),
        url="https://probe-target.invalid/secret-path",
        check_interval=60,
    )


def stored_result(check, age, status=ResultStatus.OK, data=None):
    result = Result.objects.create(
        health_check=check,
        status=status,
        data=data if data is not None else {"error_msg": "synthetic-body-marker"},
    )
    Result.objects.filter(pk=result.pk).update(created_at=NOW - age)
    return result


def assert_minimal(response, code, word):
    assert response.status_code == code
    assert response["Content-Type"] == "text/plain"
    assert response.content == f"{word}\n".encode()
    assert {"no-store", "no-cache", "max-age=0"} <= set(
        response["Cache-Control"].split(", ")
    )


def test_url_is_stable():
    assert reverse("monitor_freshness") == URL


@pytest.mark.parametrize("status", [ResultStatus.OK, ResultStatus.ERROR])
def test_fresh_ok_and_fresh_error_both_answer_200(client, scheduled_check, status):
    stored_result(scheduled_check, timedelta(seconds=30), status=status)

    response = client.get(URL)

    assert_minimal(response, 200, "fresh")
    assert b"probe-target" not in response.content
    assert b"synthetic-body-marker" not in response.content


def test_result_at_the_limit_is_fresh_and_one_second_older_is_stale(
    client, scheduled_check
):
    result = stored_result(scheduled_check, timedelta(seconds=900))
    assert_minimal(client.get(URL), 200, "fresh")

    Result.objects.filter(pk=result.pk).update(created_at=NOW - timedelta(seconds=901))
    response = client.get(URL)

    assert_minimal(response, 503, "stale")
    assert b"probe-target" not in response.content
    assert b"synthetic-body-marker" not in response.content


def test_newest_result_decides(
    client, scheduled_check, service_factory, healthcheck_factory
):
    other = healthcheck_factory(service_factory("Other"), check_interval=300)
    stored_result(scheduled_check, timedelta(hours=2))
    stored_result(other, timedelta(seconds=10))

    assert_minimal(client.get(URL), 200, "fresh")


def test_no_result_yet_answers_503_missing(client, scheduled_check):
    assert_minimal(client.get(URL), 503, "missing")


def test_no_scheduled_check_answers_503_missing(client):
    assert_minimal(client.get(URL), 503, "missing")


def test_results_of_disabled_or_unscheduled_checks_do_not_count(
    client, scheduled_check, service_factory, healthcheck_factory
):
    service = service_factory("Ignored")
    disabled = healthcheck_factory(service, disabled=True, check_interval=60)
    unscheduled = healthcheck_factory(service, check_interval=0)
    stored_result(disabled, timedelta(seconds=5))
    stored_result(unscheduled, timedelta(seconds=5))
    stored_result(scheduled_check, timedelta(hours=1))

    assert_minimal(client.get(URL), 503, "stale")

    scheduled_check.disabled = True
    scheduled_check.save(update_fields=["disabled"])

    assert_minimal(client.get(URL), 503, "missing")


def test_slow_schedule_widens_the_window(client, service_factory, healthcheck_factory):
    hourly = healthcheck_factory(service_factory("Hourly"), check_interval=3600)
    result = stored_result(hourly, timedelta(seconds=7200))
    assert_minimal(client.get(URL), 200, "fresh")

    Result.objects.filter(pk=result.pk).update(created_at=NOW - timedelta(seconds=7201))
    assert_minimal(client.get(URL), 503, "stale")


def test_configured_window_applies(client, settings, scheduled_check):
    settings.NYXBOARD_FRESHNESS_SECONDS = 300
    stored_result(scheduled_check, timedelta(seconds=301))

    assert_minimal(client.get(URL), 503, "stale")


def test_result_far_in_the_future_is_not_trusted(client, scheduled_check):
    result = stored_result(scheduled_check, -timedelta(seconds=60))
    assert_minimal(client.get(URL), 200, "fresh")

    Result.objects.filter(pk=result.pk).update(created_at=NOW + timedelta(seconds=61))
    assert_minimal(client.get(URL), 503, "stale")


def test_the_result_stored_last_decides_after_the_clock_stepped_back(
    client, scheduled_check, service_factory, healthcheck_factory
):
    other = healthcheck_factory(service_factory("Other"), check_interval=300)
    ahead = stored_result(other, -timedelta(hours=1))
    last = stored_result(scheduled_check, timedelta(seconds=10))
    assert_minimal(client.get(URL), 200, "fresh")

    # The clock reaches the old time, but nothing was stored since.
    Result.objects.filter(pk=ahead.pk).update(created_at=NOW)
    Result.objects.filter(pk=last.pk).update(created_at=NOW - timedelta(hours=1))
    assert_minimal(client.get(URL), 503, "stale")


def test_rust_agent_timestamp_format_is_read_as_utc(client, scheduled_check):
    result = stored_result(scheduled_check, timedelta(0))

    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE check_result SET created_at = %s WHERE id = %s",
            ["2026-12-09 19:59:00", result.pk],
        )
    assert_minimal(client.get(URL), 200, "fresh")

    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE check_result SET created_at = %s WHERE id = %s",
            ["2026-12-09 19:44:59", result.pk],
        )
    assert_minimal(client.get(URL), 503, "stale")


def test_login_requirement_does_not_apply(client, settings, scheduled_check):
    settings.NYXBOARD_REQUIRE_LOGIN = True
    stored_result(scheduled_check, timedelta(seconds=30))

    assert_minimal(client.get(URL), 200, "fresh")


def test_head_is_allowed_and_writes_are_rejected(client, scheduled_check):
    stored_result(scheduled_check, timedelta(seconds=30))

    head = client.head(URL)
    post = client.post(URL)

    assert head.status_code == 200
    assert head.content == b""
    assert post.status_code == 405
    assert post["Allow"] == "GET, HEAD"


def test_probe_precedes_the_configurable_admin_prefix():
    """``DJANGO_ADMIN_URL=health/`` must not shadow the probe."""
    from config import urls

    assert urls.urlpatterns[0].callback is probes.monitor_freshness


def test_shortest_schedule_counts_even_without_results(
    client, scheduled_check, service_factory, healthcheck_factory
):
    hourly = healthcheck_factory(service_factory("Hourly"), check_interval=3600)
    stored_result(hourly, timedelta(hours=1))

    assert_minimal(client.get(URL), 503, "stale")


def test_probe_work_stays_bounded_as_history_grows(
    client, scheduled_check, django_assert_num_queries
):
    def measure(extra_rows):
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO check_result (health_check_id, created_at, status, data) "
                "VALUES (%s, %s, %s, %s)",
                [(scheduled_check.pk, "2026-12-01 00:00:00", ResultStatus.OK, "{}")]
                * extra_rows,
            )
        stored_result(scheduled_check, timedelta(seconds=10))

        steps = 0

        def count_step():
            nonlocal steps
            steps += 1
            return 0

        db = connection.connection
        db.set_progress_handler(count_step, 1)
        try:
            with django_assert_num_queries(1):
                response = client.get(URL)
        finally:
            db.set_progress_handler(None, 0)
        assert_minimal(response, 200, "fresh")
        return steps

    short = measure(500)
    long = measure(4500)
    assert 0 < long <= 2 * short
