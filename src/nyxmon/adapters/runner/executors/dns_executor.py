"""DNS check executor implementation."""

import dataclasses
import logging
import time
from dataclasses import dataclass
from typing import Any, List, Protocol

import dns.asyncresolver
import dns.rdatatype
import dns.rcode
import dns.resolver

from ....domain import Check, Result, ResultStatus
from ....domain.dns_config import (
    IP_QUERY_TYPE_VERSIONS,
    DnsCheckConfig,
    normalize_dns_value,
)

logger = logging.getLogger(__name__)

#: How a server of ``dns_servers`` failed when the next one is asked.
FALLBACK_TIMEOUT = "timeout"
FALLBACK_UNREACHABLE = "unreachable"
_FALLBACK_LABELS = {
    FALLBACK_TIMEOUT: "timed out",
    FALLBACK_UNREACHABLE: "unreachable",
}


def fallback_reason(err: BaseException) -> str | None:
    """Return why ``err`` lets a ``dns_servers`` check ask the next server.

    Only a timeout or a failure to reach the server at all moves on: a
    resolution that gave up because every attempt of the single nameserver
    failed with a socket error (``OSError``) or a closed connection
    (``EOFError``). An answer, even a wrong one, an NXDOMAIN or a SERVFAIL,
    ends the check with that server's result.
    """
    if isinstance(err, dns.resolver.Timeout):
        return FALLBACK_TIMEOUT
    if isinstance(err, dns.resolver.NoNameservers):
        errors = err.kwargs.get("errors") or []
        if errors and all(
            isinstance(entry[3], (OSError, EOFError)) for entry in errors
        ):
            return FALLBACK_UNREACHABLE
    return None


def describe_failures(failures: List[dict[str, str]]) -> str:
    """Join ``server_failures`` entries as ``"192.0.2.1 timed out; ..."``."""
    return "; ".join(
        f"{failure['server']} {_FALLBACK_LABELS[failure['error']]}"
        for failure in failures
    )


@dataclass
class DnsResolverResult:
    """Structured result returned by DNS resolvers."""

    records: List[str]
    metadata: dict[str, Any]


class DnsResolver(Protocol):
    """Protocol describing the resolver interface expected by the executor."""

    async def query(self, domain: str, config: DnsCheckConfig) -> DnsResolverResult:
        """Resolve ``domain`` according to ``config`` and return structured data."""


class DnspythonResolver:
    """Resolver implementation backed by dnspython."""

    async def query(self, domain: str, config: DnsCheckConfig) -> DnsResolverResult:
        resolver = dns.asyncresolver.Resolver()

        if config.dns_server:
            resolver.nameservers = [config.dns_server]

        resolver.timeout = config.timeout
        resolver.lifetime = config.timeout

        if config.source_ip:
            answer = await resolver.resolve(
                domain, config.query_type, source=config.source_ip
            )
        else:
            answer = await resolver.resolve(domain, config.query_type)

        resolved_data: list[str] = []
        for rdata in answer:
            if config.query_type in {"A", "AAAA"}:
                resolved_data.append(rdata.to_text())
            elif config.query_type == "MX":
                resolved_data.append(rdata.exchange.to_text())
            elif config.query_type == "TXT":
                resolved_data.append(
                    " ".join(
                        [
                            s.decode() if isinstance(s, bytes) else s
                            for s in rdata.strings
                        ]
                    )
                )
            else:
                resolved_data.append(rdata.to_text())

        metadata: dict[str, Any] = {
            "response_code": dns.rcode.to_text(answer.response.rcode()),
            "questions": [
                f"{answer.qname.to_text()} IN {dns.rdatatype.to_text(answer.rdtype)}"
            ],
            "rrset": resolved_data.copy(),
            "dns_server": config.dns_server or "system",
        }

        if config.source_ip:
            metadata["source_address"] = config.source_ip

        return DnsResolverResult(records=resolved_data, metadata=metadata)


class _ServerFailed(Exception):
    """A server of ``dns_servers`` timed out or could not be reached."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class DnsCheckExecutor:
    """Executor for DNS checks.

    Performs DNS queries and validates results against expected IPs.
    """

    def __init__(self, resolver: DnsResolver | None = None) -> None:
        self._resolver: DnsResolver = resolver or DnspythonResolver()

    async def execute(self, check: Check) -> Result:
        """Execute a DNS check and return a Result."""
        start_time = time.time()

        try:
            config = DnsCheckConfig.from_dict(check.data)
            config.validate()
        except ValueError as err:
            return self._create_error_result(
                check.check_id, "configuration_error", str(err)
            )
        except Exception as err:  # noqa: BLE001 - bubble unexpected errors to result
            return self._create_error_result(
                check.check_id, "unexpected_error", str(err)
            )

        if config.dns_servers is None:
            return await self._query_and_compare(check, config, start_time)

        failures: List[dict[str, str]] = []
        for server in config.dns_servers:
            server_config = dataclasses.replace(
                config, dns_server=server, dns_servers=None
            )
            try:
                result = await self._query_and_compare(
                    check, server_config, start_time, fallback=True
                )
            except _ServerFailed as failed:
                failures.append({"server": server, "error": failed.reason})
                continue
            return self._with_fallback_data(result, config, server, failures)

        all_timeouts = all(failure["error"] == FALLBACK_TIMEOUT for failure in failures)
        result = self._create_error_result(
            check.check_id,
            FALLBACK_TIMEOUT if all_timeouts else FALLBACK_UNREACHABLE,
            f"No DNS server answered for {check.url}: {describe_failures(failures)}",
        )
        result.data["dns_servers"] = list(config.dns_servers)
        result.data["server_failures"] = failures
        return result

    def _with_fallback_data(
        self,
        result: Result,
        config: DnsCheckConfig,
        server: str,
        failures: List[dict[str, str]],
    ) -> Result:
        """Name the server that ended a ``dns_servers`` check, and warn when
        earlier servers were skipped."""
        result.data["dns_server"] = server
        result.data["dns_servers"] = list(config.dns_servers or [])
        if failures:
            warning = f"Fell back to DNS server {server}: {describe_failures(failures)}"
            result.data["server_failures"] = failures
            result.data["warning"] = warning
            logger.warning("DNS check %s: %s", result.check_id, warning)
        return result

    async def _query_and_compare(
        self,
        check: Check,
        config: DnsCheckConfig,
        start_time: float,
        *,
        fallback: bool = False,
    ) -> Result:
        """Query one server (or the system resolver) and judge the answer.

        With ``fallback`` set, a timeout or an unreachable server raises
        ``_ServerFailed`` so the caller can ask the next server.
        """
        try:
            resolver_result = await self._resolver.query(check.url, config)
            resolved_ips = resolver_result.records
            dns_metadata = resolver_result.metadata

            query_time_ms = int((time.time() - start_time) * 1000)

            if self._check_ip_match(
                resolved_ips,
                config.expected_ips,
                compare_addresses=config.query_type in IP_QUERY_TYPE_VERSIONS,
            ):
                return self._create_success_result(
                    check.check_id,
                    resolved_ips,
                    query_time_ms,
                    dns_metadata,
                )

            return self._create_mismatch_result(
                check.check_id,
                config.expected_ips,
                resolved_ips,
                query_time_ms,
                dns_metadata,
            )

        except Exception as err:  # noqa: BLE001 - classified below
            if fallback:
                reason = fallback_reason(err)
                if reason is not None:
                    raise _ServerFailed(reason) from err
            return self._classify_error(check, err)

    def _classify_error(self, check: Check, err: Exception) -> Result:
        """Turn a resolver exception into the matching error result."""
        if isinstance(err, dns.resolver.NXDOMAIN):
            return self._create_error_result(
                check.check_id,
                "nxdomain",
                f"Domain {check.url} does not exist",
            )
        if isinstance(err, dns.resolver.Timeout):
            return self._create_error_result(
                check.check_id,
                "timeout",
                f"DNS query timed out for {check.url}",
            )
        if isinstance(err, dns.resolver.NoAnswer):
            return self._create_error_result(
                check.check_id,
                "no_answer",
                f"No answer received for {check.url}",
            )
        if isinstance(err, ValueError):
            return self._create_error_result(
                check.check_id,
                "configuration_error",
                str(err),
            )
        return self._create_error_result(
            check.check_id,
            "unexpected_error",
            str(err),
        )

    def _check_ip_match(
        self,
        resolved: List[str],
        expected: List[str],
        *,
        compare_addresses: bool = True,
    ) -> bool:
        """Check if any resolved IP matches any expected IP.

        IP addresses are compared by value, so an expectation stored in upper
        case or uncompressed form (``2A01:04F8:0000::0001``) still matches the
        canonical text dnspython returns (``2a01:4f8::1``). Values that are not
        IP addresses, and every value of a non-address query (TXT, MX, ...),
        are compared exactly.

        Args:
            resolved: List of resolved IPs
            expected: List of expected IPs
            compare_addresses: Whether this is an A/AAAA query whose values
                are compared as IP addresses

        Returns:
            True if there's at least one match
        """
        if not compare_addresses:
            return bool(set(resolved) & set(expected))
        resolved_set = {normalize_dns_value(value) for value in resolved}
        expected_set = {normalize_dns_value(value) for value in expected}
        return bool(resolved_set & expected_set)

    def _create_success_result(
        self,
        check_id: int,
        resolved_ips: List[str],
        query_time_ms: int,
        metadata: dict[str, Any],
    ) -> Result:
        """Create a successful result.

        Args:
            check_id: The check ID
            resolved_ips: List of resolved IPs
            query_time_ms: Query time in milliseconds
            metadata: DNS metadata

        Returns:
            Success Result
        """
        data = {
            "resolved_ips": resolved_ips,
            "query_time_ms": query_time_ms,
            **metadata,
        }

        return Result(check_id=check_id, status=ResultStatus.OK, data=data)

    def _create_mismatch_result(
        self,
        check_id: int,
        expected: List[str],
        actual: List[str],
        query_time_ms: int,
        metadata: dict[str, Any],
    ) -> Result:
        """Create a resolution mismatch result.

        Args:
            check_id: The check ID
            expected: Expected IPs
            actual: Actual resolved IPs
            query_time_ms: Query time in milliseconds
            metadata: DNS metadata

        Returns:
            Error Result for mismatch
        """
        data = {
            "error_type": "resolution_mismatch",
            "expected": expected,
            "actual": actual,
            "query_time_ms": query_time_ms,
            **metadata,
        }

        return Result(check_id=check_id, status=ResultStatus.ERROR, data=data)

    def _create_error_result(
        self, check_id: int, error_type: str, error_msg: str
    ) -> Result:
        """Create an error result.

        Args:
            check_id: The check ID
            error_type: Type of error
            error_msg: Error message

        Returns:
            Error Result
        """
        return Result(
            check_id=check_id,
            status=ResultStatus.ERROR,
            data={"error_type": error_type, "error_msg": error_msg},
        )

    async def aclose(self) -> None:
        """Close the executor.

        DNS executor doesn't manage any resources, so this is a no-op.
        """
        pass
