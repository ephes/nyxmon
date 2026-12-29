"""Status agrees between model fallback and dashboard for tied samples."""

from datetime import datetime, timedelta, timezone

import pytest
from django.urls import reverse
from django.utils.timezone import now

from nyxboard.models import Result, StatusChoices
from nyxmon.domain import ResultStatus


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([ResultStatus.OK, ResultStatus.ERROR], StatusChoices.FAILED),
        ([ResultStatus.ERROR, ResultStatus.OK], StatusChoices.RECOVERING),
        ([ResultStatus.ERROR] + [ResultStatus.OK] * 5, StatusChoices.PASSED),
    ],
)
def test_tied_samples_use_newest_primary_key(
    client, service_factory, healthcheck_factory, result_factory, statuses, expected
):
    check = healthcheck_factory(service_factory())
    results = [result_factory(check, status=status) for status in statuses]
    Result.objects.filter(health_check=check).update(
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)
    )

    direct_status = check.get_status()
    response = client.get(
        reverse("nyxboard:healthcheck_update_status", kwargs={"check_id": check.pk})
    )

    assert response.status_code == 200
    prefetched_check = response.context["check"]
    assert [result.pk for result in prefetched_check.recent_results] == [
        result.pk for result in reversed(results)
    ][:5]
    assert prefetched_check.get_status() == expected
    assert direct_status == expected

    dashboard = client.get(reverse("nyxboard:dashboard"))
    service = dashboard.context["services"][0]
    rendered_check = service.healthcheck_set.all()[0]
    assert rendered_check.get_status() == expected
    assert rendered_check.recent_results == list(prefetched_check.recent_results)
    assert rendered_check.last_result == prefetched_check.recent_results[0]


@pytest.mark.django_db
def test_results_from_before_the_clock_stepped_back_do_not_count(
    client, service_factory, healthcheck_factory, result_factory
):
    check = healthcheck_factory(service_factory())
    ahead = [result_factory(check, status=ResultStatus.OK) for _ in range(5)]
    Result.objects.filter(health_check=check).update(
        created_at=now() + timedelta(days=1)
    )

    def statuses():
        card = client.get(
            reverse("nyxboard:healthcheck_update_status", kwargs={"check_id": check.pk})
        )
        detail = client.get(
            reverse("nyxboard:healthcheck_detail", kwargs={"check_id": check.pk})
        )
        # The history keeps showing the odd dates.
        assert detail.context["results"][:5] == ahead[::-1]
        return {
            check.get_status(),
            card.context["check"].get_status(),
            detail.context["status"],
        }

    assert statuses() == {StatusChoices.UNKNOWN}
    result_factory(check, status=ResultStatus.WARNING)
    assert statuses() == {StatusChoices.WARNING}
    result_factory(check, status=ResultStatus.ERROR)
    assert statuses() == {StatusChoices.FAILED}
    dashboard = client.get(reverse("nyxboard:dashboard"))
    rendered = dashboard.context["services"][0].healthcheck_set.all()[0]
    assert rendered.last_result.status == ResultStatus.ERROR


@pytest.mark.django_db
def test_a_result_slightly_ahead_still_counts(
    service_factory, healthcheck_factory, result_factory
):
    check = healthcheck_factory(service_factory())
    result_factory(check, status=ResultStatus.OK)
    error = result_factory(check, status=ResultStatus.ERROR)
    Result.objects.filter(pk=error.pk).update(created_at=now() + timedelta(seconds=30))
    assert check.get_status() == StatusChoices.FAILED


@pytest.mark.django_db
def test_dashboard_queries_stay_constant_and_reuse_rendered_checks(
    client,
    service_factory,
    healthcheck_factory,
    result_factory,
    django_assert_num_queries,
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    service = service_factory()

    def add_check(index):
        check = healthcheck_factory(service, name=f"synthetic check {index}")
        samples = [result_factory(check, status=ResultStatus.ERROR)] + [
            result_factory(check) for _ in range(5)
        ]
        # Equal timestamps exercise the id tie-break and the per-check limit.
        Result.objects.filter(health_check=check).update(
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)
        )
        return [sample.pk for sample in reversed(samples)][:5]

    expected = [add_check(0)]
    with CaptureQueriesContext(connection) as single:
        response = client.get(reverse("nyxboard:dashboard"))
    assert response.status_code == 200

    expected.extend(add_check(index) for index in range(1, 18))
    with CaptureQueriesContext(connection) as many:
        response = client.get(reverse("nyxboard:dashboard"))
    assert response.status_code == 200
    assert sum(query["sql"].startswith("SELECT") for query in single) == 4
    assert sum(query["sql"].startswith("SELECT") for query in many) == 4

    rendered_service = response.context["services"][0]
    with django_assert_num_queries(0):
        for _ in range(3):
            assert rendered_service.get_status() == StatusChoices.PASSED
        for check, ids in zip(
            rendered_service.healthcheck_set.all(), expected, strict=True
        ):
            assert [sample.pk for sample in check.recent_results] == ids
            assert check.last_result == check.recent_results[0]
            assert check.check_mode == "due"
            assert check.get_status() == StatusChoices.PASSED
            assert check.dashboard_status == StatusChoices.PASSED
