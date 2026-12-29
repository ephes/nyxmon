"""The forms refuse or convert what the agent would answer with an error."""

import json

import pytest
from django.urls import reverse

from nyxboard.forms import (
    DnsHealthCheckForm,
    JsonMetricsHealthCheckForm,
    SmtpHealthCheckForm,
    check_definition_revision,
)
from nyxboard.models import HealthCheck, Service
from nyxmon.domain import CheckType

pytestmark = pytest.mark.django_db

JSON_METRICS = {
    "url": "https://example.com",
    "timeout": 10.0,
    "retries": 1,
    "retry_delay": 2.0,
    "checks": [{"path": "$.queue", "op": "<", "value": 100, "severity": "warning"}],
}
SMTP = {
    "host": "mail.example.com",
    "port": 587,
    "subject_prefix": "[nyxmon]",
    "timeout": 30,
    "retries": 2,
    "retry_delay": 5,
}


@pytest.fixture
def service():
    return Service.objects.create(name="Fleet")


def form_data(service, check_type, **fields):
    base = {"name": "new", "service": service.pk, "check_interval": 300}
    return {**base, "check_type": check_type, **fields}


@pytest.mark.parametrize(
    "rules,message",
    [
        ("[]", "Enter at least one check"),
        ('["x"]', "Check 1 must be a JSON object"),
        ('[{"op": "<", "value": 1, "severity": "warning"}]', "Check 1 needs a path"),
        (
            '[{"path": "$.a", "op": "=", "value": 1, "severity": "warning"}]',
            "Check 1: op must be one of !=, <, <=, ==, >, >=",
        ),
        (
            '[{"path": "$.a", "op": "<", "value": 1}]',
            "Check 1: severity must be one of critical, warning",
        ),
    ],
)
def test_json_metrics_form_refuses_rules_the_agent_refuses(service, rules, message):
    form = JsonMetricsHealthCheckForm(
        form_data(
            service,
            CheckType.JSON_METRICS,
            url="https://example.com",
            timeout=10,
            retries=1,
            retry_delay=2,
            checks_json=rules,
        )
    )
    assert not form.is_valid()
    assert form.errors["checks_json"] == [message]


@pytest.mark.parametrize("stored_auth", [None, {"username": "old", "password": "x"}])
def test_new_basic_auth_username_needs_its_password(client, service, stored_auth):
    data = dict(JSON_METRICS)
    if stored_auth is not None:
        data["auth"] = stored_auth
    check = HealthCheck.objects.create(
        service=service,
        name="api",
        check_type=CheckType.JSON_METRICS,
        url=data["url"],
        data=data,
    )
    url = reverse("nyxboard:healthcheck_update", args=[check.pk])
    fields = form_data(
        service,
        CheckType.JSON_METRICS,
        **{key: data[key] for key in ("url", "timeout", "retries", "retry_delay")},
        checks_json=json.dumps(data["checks"]),
        definition_revision=check_definition_revision(check),
    )

    response = client.post(url, {**fields, "auth_username": "new"})

    assert response.status_code == 200
    assert "auth_password" in response.context["form"].errors
    check.refresh_from_db()
    assert check.data == data


@pytest.mark.parametrize(
    "typed,stored",
    [
        ("bücher.example", "xn--bcher-kva.example"),
        ("_dmarc.bücher.example", "_dmarc.xn--bcher-kva.example"),
        ("_dmarc.example.com", "_dmarc.example.com"),
    ],
)
def test_dns_form_stores_the_xn_form_the_agent_queries(service, typed, stored):
    form = DnsHealthCheckForm(
        form_data(
            service,
            CheckType.DNS,
            url=typed,
            expected_ips="192.0.2.1",
            query_type="A",
            timeout=5,
        )
    )
    assert form.is_valid(), form.errors
    assert form.save().url == stored


def test_dns_form_refuses_a_name_without_xn_form(service):
    form = DnsHealthCheckForm(form_data(service, CheckType.DNS, url="bü cher.example"))
    assert not form.is_valid()
    assert "url" in form.errors


def test_smtp_form_stores_mail_domains_in_xn_form(service):
    config = {**SMTP, "tls_mode": "starttls", "verify": "true"}
    config |= {"from_addr": "nyx@bücher.example", "to_addr": "to@bücher.example"}
    form = SmtpHealthCheckForm(form_data(service, CheckType.SMTP, **config))
    assert form.is_valid(), form.errors
    data = form.save().data
    assert data["from_addr"] == "nyx@xn--bcher-kva.example"
    assert data["to_addr"] == "to@xn--bcher-kva.example"


@pytest.mark.parametrize("check_type", ["smtp", "imap", "json-metrics"])
def test_only_an_edit_offers_to_keep_the_stored_password(
    client, service_factory, healthcheck_factory, check_type
):
    hint = "Leave blank to keep existing"
    check = healthcheck_factory(service_factory(), check_type=check_type)
    edit = client.get(reverse("nyxboard:healthcheck_update", args=[check.pk]))
    create = client.get(reverse("nyxboard:healthcheck_create") + f"?type={check_type}")
    assert hint in edit.content.decode()
    assert hint not in create.content.decode()
