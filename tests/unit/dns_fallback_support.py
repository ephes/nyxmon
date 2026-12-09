"""Fake resolver for the ``dns_servers`` fallback cases.

The cases live in ``agent-rs/fixtures/dns_fallback.json`` and are replayed by
both the Python executor (``test_dns_fallback.py``) and the Rust agent
(``agent-rs/crates/nyxmon-checks/src/dns/tests.rs``), so the two agents report
the same results. Each case maps a server (``"system"`` for the system
resolver) to its behaviour: ``answer`` (records), ``timeout``,
``unreachable`` (every attempt failed with a socket error), ``servfail``,
``nxdomain`` or ``no_answer``. The fake raises the exceptions dnspython raises
for these.
"""

from pathlib import Path
from typing import Any

import dns.message
import dns.resolver

from nyxmon.adapters.runner.executors.dns_executor import (
    DnsCheckExecutor,
    DnsResolverResult,
)
from nyxmon.domain import Check, CheckType
from nyxmon.domain.dns_config import DnsCheckConfig

FIXTURE = (
    Path(__file__).resolve().parents[2] / "agent-rs" / "fixtures" / "dns_fallback.json"
)


class FakeResolver:
    """Answers per server as a case's ``servers`` map says."""

    def __init__(self, servers: dict[str, dict[str, Any]]) -> None:
        self.servers = servers
        self.queried: list[str] = []

    async def query(self, domain: str, config: DnsCheckConfig) -> DnsResolverResult:
        server = config.dns_server or "system"
        self.queried.append(server)
        behaviour = self.servers[server]
        nameserver = f"Do53:{server}@53"
        if "answer" in behaviour:
            records = list(behaviour["answer"])
            metadata: dict[str, Any] = {
                "response_code": "NOERROR",
                "questions": [f"{domain}. IN {config.query_type}"],
                "rrset": records.copy(),
                "dns_server": config.dns_server or "system",
            }
            if config.source_ip:
                metadata["source_address"] = config.source_ip
            return DnsResolverResult(records=records, metadata=metadata)
        if behaviour.get("timeout"):
            raise dns.resolver.LifetimeTimeout(timeout=config.timeout, errors=[])
        request = dns.message.make_query(domain, config.query_type)
        if behaviour.get("unreachable"):
            raise dns.resolver.NoNameservers(
                request=request,
                errors=[
                    (
                        nameserver,
                        False,
                        53,
                        ConnectionRefusedError(61, "Connection refused"),
                        None,
                    )
                ],
            )
        if behaviour.get("servfail"):
            raise dns.resolver.NoNameservers(
                request=request,
                errors=[(nameserver, False, 53, "SERVFAIL", None)],
            )
        if behaviour.get("nxdomain"):
            raise dns.resolver.NXDOMAIN()
        if behaviour.get("no_answer"):
            raise dns.resolver.NoAnswer()
        raise AssertionError(f"unknown behaviour {behaviour!r}")


async def run_case(case: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Run one fixture case; return its outcome and the servers queried."""
    resolver = FakeResolver(case["servers"])
    executor = DnsCheckExecutor(resolver=resolver)
    check = Check(
        check_id=1,
        service_id=1,
        name="dns",
        check_type=CheckType.DNS,
        url=case["url"],
        data=case["data"],
    )
    result = await executor.execute(check)
    data = dict(result.data)
    if "query_time_ms" in data:
        assert isinstance(data["query_time_ms"], int) and data["query_time_ms"] >= 0
        data["query_time_ms"] = "<ms>"
    outcome = {"status": result.status, "keys": list(data), "data": data}
    return outcome, resolver.queried
