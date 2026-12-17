"""Maintenance windows reuse the agent's notification suppression."""

import json
from datetime import datetime, timezone
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.db import connection

from nyxboard import maintenance, probes
from nyxboard.models import HealthCheck

pytestmark = pytest.mark.django_db

NOW = 1_800_000_000


@pytest.fixture
def web(service_factory, healthcheck_factory):
    service = service_factory("Homepage")
    plain = healthcheck_factory(service, name="site", data={"timeout": 5})
    own = healthcheck_factory(
        service,
        name="backup",
        data={"notification_suppression": {"url": "https://backup.invalid/"}},
    )
    other = healthcheck_factory(service_factory("Mail"), name="smtp", data={})
    return plain, own, other


def data(check):
    check.refresh_from_db()
    return check.data


def test_start_writes_a_marked_block_and_keeps_own_suppression(web):
    plain, own, other = web

    report = maintenance.start(["homepage"], 1800, "deploy homepage", NOW)

    block = data(plain)["notification_suppression"]
    assert block["url"] == f"http://127.0.0.1:8000/maintenance/until/{NOW + 1800}/"
    assert block["reason"] == "maintenance window: deploy homepage"
    entry = {"id": report.window_id, "until": NOW + 1800, "reason": "deploy homepage"}
    assert block["maintenance_window"] == {**entry, "windows": [entry]}
    assert data(plain)["timeout"] == 5
    assert data(own)["notification_suppression"] == {"url": "https://backup.invalid/"}
    assert "notification_suppression" not in data(other)
    assert len(report.covered) == 1 and len(report.own_suppression) == 1


def test_endpoint_says_running_until_the_end_second(client, monkeypatch):
    def at(epoch):
        monkeypatch.setattr(
            probes,
            "current_time",
            lambda: datetime.fromtimestamp(epoch, timezone.utc),
        )

    at(NOW - 1)
    response = client.get(f"/maintenance/until/{NOW}/")
    assert response.status_code == 200
    assert response.json() == {"last_status": "running", "until_epoch": NOW}
    assert "no-store" in response["Cache-Control"]
    at(NOW)
    assert client.get(f"/maintenance/until/{NOW}/").json()["last_status"] == "finished"


def test_endpoint_needs_no_login(client, settings):
    settings.NYXBOARD_REQUIRE_LOGIN = True
    assert client.get(f"/maintenance/until/{NOW}/").status_code == 200
    assert client.get("/maintenance/until/abc/").status_code == 404


def ids(check):
    marker = data(check)["notification_suppression"]["maintenance_window"]
    return sorted(w["id"] for w in marker["windows"])


def test_overlapping_windows_each_hold_until_their_own_end(web):
    plain, _, _ = web
    manual = maintenance.start(["Homepage"], 1800, "manual", NOW, window_id="aaaa")
    deploy = maintenance.start(["Homepage"], 600, "deploy", NOW, window_id="bbbb")
    assert ids(plain) == ["aaaa", "bbbb"]
    marker = data(plain)["notification_suppression"]["maintenance_window"]
    assert (marker["id"], marker["until"]) == ("aaaa", NOW + 1800)

    # The longer manual window ends first: the deploy still holds the check.
    maintenance.end(None, NOW + 60, window_id=manual.window_id)
    block = data(plain)["notification_suppression"]
    assert ids(plain) == ["bbbb"]
    assert block["url"].endswith(f"/{NOW + 600}/")

    maintenance.end(None, NOW + 120, window_id=deploy.window_id)
    assert data(plain) == {"timeout": 5}


def test_ending_an_unknown_id_changes_nothing(web):
    plain, _, _ = web
    maintenance.start(["Homepage"], 600, "deploy", NOW, window_id="aaaa")
    before = data(plain)
    report = maintenance.end(None, NOW + 1, window_id="zzzz")
    assert report.changed == [] and data(plain) == before


def test_duplicate_service_names_cover_every_row(service_factory, healthcheck_factory):
    first = healthcheck_factory(service_factory("Twin"), name="a", data={})
    second = healthcheck_factory(service_factory("twin"), name="b", data={})

    maintenance.start(["TWIN"], 600, "deploy", NOW)
    assert "notification_suppression" in data(first)
    assert "notification_suppression" in data(second)
    assert len(maintenance.active(NOW)) == 2

    maintenance.start(None, 600, "all", NOW, window_id="cccc")
    assert all("cccc" in ids(check) for check in (first, second))


def test_a_check_moved_to_another_service_is_not_written(
    web, service_factory, monkeypatch
):
    plain, _, _ = web
    elsewhere = service_factory("Elsewhere")
    real_swap = maintenance._swap

    def moving_swap(row, old_raw, new_data):
        HealthCheck.objects.filter(pk=row.check_id).update(service=elsewhere)
        return real_swap(row, old_raw, new_data)

    monkeypatch.setattr(maintenance, "_swap", moving_swap)
    report = maintenance.start(["Homepage"], 600, "deploy", NOW)

    assert data(plain) == {"timeout": 5}
    assert any("check" in label for label in report.skipped)


def test_stored_null_data_is_an_empty_configuration(web):
    plain, _, _ = web
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE health_check SET data = 'null' WHERE id = %s", [plain.pk]
        )
    maintenance.start(["Homepage"], 600, "deploy", NOW)
    assert list(data(plain)) == ["notification_suppression"]


def test_end_with_grace_shortens_and_never_lengthens(web):
    plain, _, _ = web
    report = maintenance.start(["Homepage"], 1800, "deploy", NOW)

    maintenance.end(None, NOW + 60, window_id=report.window_id, grace_seconds=120)
    marker = data(plain)["notification_suppression"]["maintenance_window"]
    assert marker["until"] == NOW + 180
    assert marker["windows"][0]["until"] == NOW + 180
    assert data(plain)["notification_suppression"]["url"].endswith(f"/{NOW + 180}/")

    maintenance.end(None, NOW + 70, window_id=report.window_id, grace_seconds=600)
    assert (
        data(plain)["notification_suppression"]["maintenance_window"]["until"]
        == NOW + 180
    )


def test_end_never_touches_own_suppression(web):
    _, own, _ = web
    maintenance.end(None, NOW)
    assert data(own)["notification_suppression"] == {"url": "https://backup.invalid/"}


def test_prune_removes_only_expired_blocks(web):
    plain, _, other = web
    maintenance.start(["Homepage"], 60, "short", NOW)
    maintenance.start(["Mail"], 3600, "long", NOW)

    maintenance.prune(NOW + 60)

    assert data(plain) == {"timeout": 5}
    assert "notification_suppression" in data(other)
    assert [w.service_name for w in maintenance.active(NOW + 60)] == ["Mail"]


def test_concurrent_change_is_not_overwritten(web, monkeypatch):
    plain, _, _ = web
    real_swap = maintenance._swap
    calls = []

    def racing_swap(row, old_raw, new_data):
        if not calls:
            # A deploy upsert lands between read and write.
            HealthCheck.objects.filter(pk=row.check_id).update(data={"timeout": 9})
        calls.append(row.check_id)
        return real_swap(row, old_raw, new_data)

    monkeypatch.setattr(maintenance, "_swap", racing_swap)
    maintenance.start(["Homepage"], 600, "deploy", NOW)

    stored = data(plain)
    assert stored["timeout"] == 9
    assert stored["notification_suppression"]["maintenance_window"]["until"] == (
        NOW + 600
    )


def test_start_validates_before_writing(web):
    plain, _, _ = web
    with pytest.raises(maintenance.MaintenanceError):
        maintenance.start(["Homepage"], 59, "deploy", NOW)
    with pytest.raises(maintenance.MaintenanceError):
        maintenance.start(["Homepage"], 600, "line\nbreak", NOW)
    with pytest.raises(maintenance.MaintenanceError):
        maintenance.start(["Homepage"], 600, "x" * 81, NOW)
    assert data(plain) == {"timeout": 5}


def test_stored_data_stays_valid_json_text(web):
    plain, _, _ = web
    maintenance.start(["Homepage"], 600, "deploy", NOW)
    with connection.cursor() as cursor:
        cursor.execute("SELECT data FROM health_check WHERE id = %s", [plain.pk])
        raw = cursor.fetchone()[0]
    assert json.loads(raw)["notification_suppression"]["timeout"] == 3


def run(*args):
    out, err = StringIO(), StringIO()
    call_command("maintenance", *args, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def test_command_start_list_end(web):
    plain, _, _ = web
    out, _ = run(
        "start", "--service", "homepage", "--minutes", "30", "--reason", "deploy"
    )
    first = out.splitlines()[0]
    assert first.startswith("window=") and " until=" in first
    window_id = first.split()[0].removeprefix("window=")
    assert "not covered (own suppression): Homepage / backup" in out

    listed, _ = run("list")
    assert f"{window_id} until" in listed and "Homepage / site" in listed

    out, _ = run("end", "--id", window_id)
    assert "Ended on 1 check(s)." in out
    assert data(plain) == {"timeout": 5}
    assert run("list")[0].strip() == "No open maintenance window."


def test_command_refuses_unknown_service_before_writing(web):
    plain, _, _ = web
    with pytest.raises(CommandError, match="unknown service"):
        run(
            "start",
            "--service",
            "Homepage",
            "--service",
            "nope",
            "--minutes",
            "5",
            "--reason",
            "x",
        )
    assert data(plain) == {"timeout": 5}

    _, err = run(
        "start",
        "--service",
        "Homepage",
        "--service",
        "nope",
        "--ignore-missing",
        "--minutes",
        "5",
        "--reason",
        "x",
    )
    assert "unknown service(s): nope" in err
    assert "notification_suppression" in data(plain)


def test_command_needs_a_scope():
    with pytest.raises(CommandError, match="--service"):
        run("start", "--minutes", "5", "--reason", "x")
    with pytest.raises(CommandError, match="either"):
        run("end", "--all", "--service", "Mail")


@pytest.mark.parametrize("now, suppressed", [(NOW + 599, True), (NOW + 600, False)])
def test_block_drives_the_suppression_contract(monkeypatch, now, suppressed):
    """The written block plus the endpoint payload is what the agent evaluates."""
    from nyxmon.domain.models import Check, CheckType
    from nyxmon.service_layer import notification_suppression as ns

    block = maintenance.suppression_block(
        [{"id": "ab12", "until": NOW + 600, "reason": "deploy"}]
    )
    fetched = []

    def fetch(url, *, timeout, auth):
        fetched.append((url, timeout, auth))
        return maintenance.endpoint_payload(NOW + 600, now)

    monkeypatch.setattr(ns, "_fetch_payload", fetch)
    check = Check(
        check_id=1,
        service_id=1,
        name="site",
        check_type=CheckType.HTTP,
        url="https://example.invalid/",
        data={"notification_suppression": block},
    )

    details = ns.notification_suppression_details(check, now_epoch=now)

    assert fetched == [(block["url"], 3, None)]
    if suppressed:
        assert details is not None
        assert details["reason"] == "maintenance window: deploy"
        assert details["source_status"] == "running"
    else:
        assert details is None


def test_prune_and_end_keep_the_stored_endpoint_base(web, settings):
    plain, _, other = web
    settings.NYXBOARD_MAINTENANCE_BASE_URL = "http://127.0.0.1:9999"
    maintenance.start(["Homepage"], 600, "a", NOW, window_id="aaaa")
    maintenance.start(["Homepage"], 60, "b", NOW, window_id="bbbb")
    maintenance.start(["Mail"], 600, "c", NOW, window_id="cccc")
    settings.NYXBOARD_MAINTENANCE_BASE_URL = "http://127.0.0.1:1"
    mail_before = data(other)

    maintenance.prune(NOW + 60)
    assert data(other) == mail_before
    assert data(plain)["notification_suppression"]["url"] == (
        f"http://127.0.0.1:9999/maintenance/until/{NOW + 600}/"
    )
    assert ids(plain) == ["aaaa"]

    maintenance.start(["Mail"], 1200, "d", NOW + 60, window_id="dddd")
    maintenance.end(None, NOW + 70, window_id="dddd", grace_seconds=0)
    assert data(other)["notification_suppression"]["url"] == (
        f"http://127.0.0.1:1/maintenance/until/{NOW + 600}/"
    )
    maintenance.end(None, NOW + 80, window_id="aaaa", grace_seconds=60)
    assert data(plain)["notification_suppression"]["url"] == (
        f"http://127.0.0.1:9999/maintenance/until/{NOW + 140}/"
    )
