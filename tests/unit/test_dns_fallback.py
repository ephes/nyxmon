"""The ``dns_servers`` fallback against the cases shared with the Rust agent."""

import json
import logging
from typing import Any

import dns.exception
import dns.message
import dns.resolver
import pytest

from nyxmon.adapters.runner.executors.dns_executor import fallback_reason
from nyxmon.domain.dns_config import DnsCheckConfig

from dns_fallback_support import FIXTURE, run_case

CASES = json.loads(FIXTURE.read_text())


@pytest.mark.parametrize("case", CASES["executor_cases"], ids=lambda case: case["name"])
@pytest.mark.anyio
async def test_executor_cases(case: dict[str, Any]) -> None:
    outcome, queried = await run_case(case)
    assert queried == case["queried"]
    assert outcome == case["outcome"]


@pytest.mark.parametrize(
    "case", CASES["config_cases"], ids=lambda case: repr(case["data"])
)
def test_config_cases(case: dict[str, Any]) -> None:
    expected = case["outcome"]
    if "error" in expected:
        with pytest.raises(ValueError) as excinfo:
            DnsCheckConfig.from_dict(case["data"])
        assert str(excinfo.value) == expected["error"]
    else:
        config = DnsCheckConfig.from_dict(case["data"])
        assert config.dns_servers == expected["ok"]["dns_servers"]


def _by_name(name: str) -> dict[str, Any]:
    return next(case for case in CASES["executor_cases"] if case["name"] == name)


def test_fixture_pins_the_acceptance_criteria() -> None:
    fallback = _by_name("ns1 times out, ns2 answers correctly")
    assert fallback["outcome"]["status"] == "ok"
    assert fallback["outcome"]["data"]["dns_server"] == "198.51.100.53"
    assert "warning" in fallback["outcome"]["data"]

    wrong = _by_name("ns1 answers wrongly, ns2 is not asked")
    assert wrong["outcome"]["status"] == "error"
    assert wrong["queried"] == ["192.0.2.53"]

    both = _by_name("both servers time out")
    assert both["outcome"]["status"] == "error"
    assert both["outcome"]["data"]["error_type"] == "timeout"


@pytest.mark.anyio
async def test_fallback_logs_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    await run_case(_by_name("ns1 times out, ns2 answers correctly"))
    assert "Fell back to DNS server 198.51.100.53" in caplog.text


def test_old_configs_serialize_unchanged() -> None:
    data = {"expected_ips": ["192.0.2.1"], "dns_server": "192.0.2.53"}
    assert "dns_servers" not in DnsCheckConfig.from_dict(data).to_dict()
    listed = {"expected_ips": ["192.0.2.1"], "dns_servers": ["192.0.2.53"]}
    assert DnsCheckConfig.from_dict(listed).to_dict()["dns_servers"] == ["192.0.2.53"]


def _no_nameservers(*errors: object) -> dns.resolver.NoNameservers:
    request = dns.message.make_query("a.test", "A")
    return dns.resolver.NoNameservers(
        request=request,
        errors=[("Do53:192.0.2.53@53", False, 53, error, None) for error in errors],
    )


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (dns.resolver.LifetimeTimeout(timeout=1.0, errors=[]), "timeout"),
        (_no_nameservers(ConnectionRefusedError(61, "refused")), "unreachable"),
        (_no_nameservers(OSError(65, "No route"), EOFError()), "unreachable"),
        (_no_nameservers(OSError(65, "No route"), "SERVFAIL"), None),
        (_no_nameservers("REFUSED"), None),
        (_no_nameservers(dns.exception.FormError()), None),
        (_no_nameservers(dns.exception.Timeout(), OSError(65, "x")), None),
        (_no_nameservers(), None),
        (dns.resolver.NXDOMAIN(), None),
        (dns.resolver.NoAnswer(), None),
        (ValueError("bad"), None),
    ],
)
def test_fallback_reason(error: BaseException, reason: str | None) -> None:
    assert fallback_reason(error) == reason
