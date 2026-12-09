import os
import anyio
import logging
import math
import threading
from functools import lru_cache
from time import time as current_epoch

from typing import Any, Callable, Iterable, Protocol
from contextlib import asynccontextmanager

from anyio import to_thread
from anyio.from_thread import BlockingPortalProvider

from .repositories.in_memory import InMemoryStore
from .repositories.interface import (
    DELIVERY_PENDING_KEY,
    CollectorIncident,
    CollectorIncidentAlert,
)
from ..domain import Auto
from ..domain.dns_config import MAX_DNS_SERVERS
from ..domain.commands import (
    AddCheckResult,
    ExecuteChecks,
    IntakeStop,
    StartCollector,
    StopCollector,
)
from ..domain.models import (
    Check,
    CheckResult,
    Result,
    ResultStatus,
    ResultStatusType,
)
from ..service_layer import MessageBus

logger = logging.getLogger(__name__)

DEFAULT_SHUTDOWN_GRACE_SECONDS = 5
# After the grace period, how long results that finished in time get to be
# persisted (and alerted) before the remaining leases are released.
SHUTDOWN_FLUSH_SECONDS = 15
DEFAULT_PROCESSING_LEASE_SECONDS = 900
RESULT_HANDLING_BUDGET_SECONDS = 60
MAX_DERIVED_PROCESSING_LEASE_SECONDS = 3600
ABANDONED_BATCH_REMINDER_SECONDS = 3600
ABANDONED_BATCH_RETRY_SECONDS = 60

# Collector-level incidents are keyed by kind, not by batch: a wedged executor
# or a burst of expired leases is ONE incident that is deduplicated across
# collector iterations and across process restarts, and reminded about on
# elapsed wall-clock time.
COLLECTOR_STALE_BATCH_INCIDENT_KEY = "collector:stale_processing_lease"
COLLECTOR_PAUSED_INCIDENT_KEY = "collector:execution_paused"

# Elapsed-time reminder for an ongoing stale-lease incident. Sample counts are
# deliberately not used: they mean a different interval for every check.
STALE_BATCH_REMINDER_SECONDS = 3600
# Quiet period before a stale-lease incident is considered resolved. A restart
# storm spans several collector iterations, so a single quiet iteration must
# not close the incident and let the next iteration alert again.
STALE_BATCH_RESOLVE_AFTER_SECONDS = 900
# Bounds on what an incident payload/message may carry, so a large batch can
# never produce an unbounded notification.
INCIDENT_CHECK_SAMPLE_LIMIT = 20
INCIDENT_MESSAGE_ID_LIMIT = 10
# Reclaim is bounded per call, so a restart storm spans several calls. Draining
# them inside one iteration recovers the whole batch at once and lets the single
# incident alert report the real size instead of one page-sized slice of it.
MAX_STALE_RECLAIM_ROUNDS = 20


@lru_cache(maxsize=None)
def _processing_lease_seconds_from_value(value: str) -> int:
    if not value:
        return DEFAULT_PROCESSING_LEASE_SECONDS
    try:
        parsed = int(value)
    except ValueError:
        logger.warning(
            "NYXMON_PROCESSING_LEASE_SECONDS is invalid; using default %s",
            DEFAULT_PROCESSING_LEASE_SECONDS,
        )
        return DEFAULT_PROCESSING_LEASE_SECONDS
    if parsed < 30:
        logger.warning("NYXMON_PROCESSING_LEASE_SECONDS is below 30; clamping to 30")
        return 30
    return parsed


def processing_lease_seconds() -> int:
    value = os.environ.get("NYXMON_PROCESSING_LEASE_SECONDS", "").strip()
    return _processing_lease_seconds_from_value(value)


@lru_cache(maxsize=None)
def _shutdown_grace_from_value(value: str) -> float:
    if not value:
        return DEFAULT_SHUTDOWN_GRACE_SECONDS
    try:
        parsed = float(value)
        if math.isfinite(parsed) and 0 <= parsed <= 30:
            return parsed
    except ValueError:
        pass
    logger.warning("NYXMON_SHUTDOWN_GRACE_SECONDS must be between 0 and 30; using 5")
    return DEFAULT_SHUTDOWN_GRACE_SECONDS


def shutdown_grace_seconds() -> float:
    return _shutdown_grace_from_value(
        os.environ.get("NYXMON_SHUTDOWN_GRACE_SECONDS", "").strip()
    )


def estimated_check_runtime_seconds(
    check: Check, warning_keys: set[tuple[int, str]] | None = None
) -> int:
    """Conservatively estimate a configured check's legitimate runtime."""
    data = check.data if isinstance(check.data, dict) else {}

    def non_negative_number(name: str, default: float) -> float:
        value = data.get(name, default)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                parsed = float(value)
                if math.isfinite(parsed):
                    return min(
                        max(0.0, parsed),
                        float(MAX_DERIVED_PROCESSING_LEASE_SECONDS + 1),
                    )
            except OverflowError:
                pass
        if isinstance(value, str):
            try:
                parsed = float(value)
                if math.isfinite(parsed):
                    return min(
                        max(0.0, parsed),
                        float(MAX_DERIVED_PROCESSING_LEASE_SECONDS + 1),
                    )
            except (ValueError, OverflowError):
                pass
        warning_key = (check.check_id, name)
        if warning_keys is not None and warning_key not in warning_keys:
            logger.warning(
                "check_id=%s has non-numeric %s; using runtime-estimate default %s",
                check.check_id,
                name,
                default,
            )
            warning_keys.add(warning_key)
        return default

    explicit_budget = non_negative_number("max_runtime_seconds", 0)
    if explicit_budget:
        return math.ceil(explicit_budget)

    if check.check_type == "ping":
        # One single-echo process per attempt, each bounded by timeout plus the
        # executor's process grace, preceded by a DNS lookup bounded by timeout.
        count = max(1, math.floor(non_negative_number("count", 3)))
        ping_timeout = non_negative_number("timeout", 5)
        interval = non_negative_number("interval", 1)
        return math.ceil((count + 1) * (ping_timeout + 2) + (count - 1) * interval + 30)

    retries = math.floor(non_negative_number("retries", 0))
    retry_delay = non_negative_number("retry_delay", 0)
    timeout = non_negative_number("timeout", 10)
    if check.check_type == "imap":
        per_attempt = timeout * 8
    elif check.check_type == "smtp":
        per_attempt = timeout * 5
    elif check.check_type == "tcp":
        per_attempt = (
            non_negative_number("connect_timeout", 10)
            + non_negative_number("tls_handshake_timeout", 10)
            + timeout
        )
    elif check.check_type == "dns":
        # A dns_servers check asks its servers one after another, each
        # bounded by timeout.
        servers = data.get("dns_servers")
        count = len(servers) if isinstance(servers, list) else 0
        per_attempt = timeout * min(max(count, 1), MAX_DNS_SERVERS)
    else:
        per_attempt = timeout
    return math.ceil((retries + 1) * per_attempt + retries * retry_delay + 30)


class CollectorIncidentStore(Protocol):
    """The persistence surface a collector needs for its own incidents."""

    def get_collector_incident(self, incident_key: str) -> CollectorIncident | None: ...

    def claim_collector_incident_alert(
        self,
        incident_key: str,
        *,
        now: int,
        reminder_seconds: int,
        payload: dict[str, Any] | None = None,
    ) -> CollectorIncidentAlert: ...

    def close_collector_incident(
        self, incident_key: str
    ) -> CollectorIncident | None: ...


class SiteObserver(Protocol):
    """The site connectivity observer, as far as the collector needs it.

    Kept structural on purpose: the collector starts and stops the observer
    and asks it to report misclassified checks, but knows nothing about
    probing, snapshots or the incident payload.
    """

    async def run(self) -> None:
        """Probe until :meth:`stop` is called."""
        ...

    def stop(self) -> None:
        """Ask :meth:`run` to return after the current interval."""
        ...

    def warn_unobserved_requirements(self, checks: Iterable[Any]) -> None:
        """Warn once per check that requires a path this site does not observe."""
        ...


def _result_status(status: str) -> ResultStatusType:
    """Narrow a persisted/observer-supplied status to the result literal."""
    if status == ResultStatus.OK:
        return ResultStatus.OK
    if status == ResultStatus.WARNING:
        return ResultStatus.WARNING
    return ResultStatus.ERROR


def build_incident_notification(
    *,
    incident_key: str,
    name: str,
    error_type: str,
    error_msg: str,
    status: ResultStatusType = ResultStatus.ERROR,
    opsgate_ticket: bool = True,
    alert_count: int = 0,
) -> tuple[Check, Result]:
    """Build the synthetic check/result pair of a collector-scoped alert.

    The check row exists only to reuse the notifier's message and ticket
    shape; it is never persisted. ``incident_key`` gives the alert a stable
    identity so downstream ticketing deduplicates it too.

    Args:
        incident_key: Persisted identity of the incident.
        name: Human readable name shown in the message.
        error_type: Machine readable kind of the incident.
        error_msg: The message body.
        status: Severity of the synthetic result.
        opsgate_ticket: When ``False``, the result asks the notifier to open no
            remediation ticket, which is what a "the event is over" summary
            needs.
        alert_count: How many alerts this incident has produced so far.

    Returns:
        The check and result to hand to the process notifier.
    """
    check = Check(
        check_id=0,
        service_id=0,
        name=name,
        check_type="internal",
        url="internal://collector",
        data={},
    )
    data: dict[str, Any] = {
        "error_type": error_type,
        "error_msg": error_msg,
        "incident_key": incident_key,
        "incident_alert_count": alert_count,
    }
    if not opsgate_ticket:
        data["opsgate_ticket"] = False
    return check, Result(check_id=0, status=status, data=data)


def site_incident_notifier(
    process_notifier: Callable[[Check, Result], bool | None],
) -> Callable[[str, str, str, str, str, bool], bool]:
    """Adapt the process notifier to the observer's ``SiteNotifier`` callable.

    Args:
        process_notifier: The collector-wide notifier, normally
            ``Notifier.notify_check_failed``.

    Returns:
        A callable taking ``(incident_key, name, error_type, error_msg,
        status, opsgate_ticket)`` and returning whether the message was
        delivered. Only a literal ``False`` from the notifier counts as a
        failure, so a notifier that reports nothing stays "delivered".
    """

    def send(
        incident_key: str,
        name: str,
        error_type: str,
        error_msg: str,
        status: str,
        opsgate_ticket: bool,
    ) -> bool:
        check, result = build_incident_notification(
            incident_key=incident_key,
            name=name,
            error_type=error_type,
            error_msg=error_msg,
            status=_result_status(status),
            opsgate_ticket=opsgate_ticket,
        )
        try:
            return process_notifier(check, result) is not False
        except Exception:
            logger.exception(
                "failed to send the site connectivity notification for %s",
                incident_key,
            )
            return False

    return send


class CheckCollector(Protocol):
    """A protocol for a check collector."""

    def __init__(self, *, interval: int = 1) -> None: ...

    def start(self) -> None:
        """Start the collector."""
        ...

    def stop(self) -> None:
        """Stop the collector."""
        ...

    def set_portal_provider(self, portal_provider) -> None:
        """Set the portal provider for the collector."""
        pass

    def set_message_bus(self, bus: MessageBus) -> None:
        """Set the message bus for the collector."""

    def set_recovery_handler(self, handler: Callable[[AddCheckResult], bool]) -> None:
        """Set the isolated handler used for lease-recovery results."""

    def set_process_notifier(
        self, notifier: Callable[[Check, Result], bool | None]
    ) -> None:
        """Set the notifier for collector-wide failures without a check row."""

    def set_incident_store(self, store: CollectorIncidentStore) -> None:
        """Set the store that persists collector-level incident state."""

    def set_site_observer(self, observer: SiteObserver) -> None:
        """Attach the site connectivity observer to run beside collection."""


@asynccontextmanager
async def running_collector(bus):
    """Context manager for collector lifecycle"""
    bus.handle(StartCollector())
    try:
        yield
    finally:
        # Shutdown must not share the executing batch's mutable bus queue.
        bus.command_handlers[StopCollector](StopCollector())
        # Optional: wait a bit for collector to shut down cleanly
        await anyio.sleep(0.1)


class AsyncCheckCollector(CheckCollector):
    def __init__(self, *, interval: int = 1) -> None:
        self.interval = interval
        self._running = False
        self._stop_requested = threading.Event()
        self._shutdown_done = threading.Event()
        self._intake_stop = IntakeStop()
        self._active_batch_checks: list[Check] = []
        self._thread = Auto
        self._bus = Auto
        self._last_lease_warning: tuple[int, int] | None = None
        self._last_lease_cap_warning: int | None = None
        self._batch_limiter: anyio.CapacityLimiter | None = None
        self._cached_required_lease = 0
        self._runtime_budget_refresh_at = 0.0
        self._runtime_estimate_warning_keys: set[tuple[int, str]] = set()
        self._abandoned_batch_done: threading.Event | None = None
        self._abandoned_batch_checks: list[Check] = []
        self._recovery_handler: Callable[[AddCheckResult], bool] | None = None
        self._process_notifier: Callable[[Check, Result], bool | None] | None = None
        # Incident dedup/reminder state is persisted, not held in memory, so a
        # deploy or crash mid-incident cannot re-alert. The in-memory default
        # keeps a collector that was never handed a store from degrading to
        # one alert per iteration.
        self._incident_store: CollectorIncidentStore = InMemoryStore()
        self._incident_retry_keys: set[str] = set()
        self._startup_incidents_reconciled = False
        self._site_observer: SiteObserver | None = None

    def set_portal_provider(self, portal_provider: BlockingPortalProvider) -> None:
        """Set the portal provider for the collector."""
        self._portal_provider = portal_provider

    def set_message_bus(self, bus: MessageBus) -> None:
        """Set the message bus for the collector."""
        self._bus = bus

    def set_recovery_handler(self, handler: Callable[[AddCheckResult], bool]) -> None:
        """Use a handler with its own unit of work outside a wedged batch."""
        self._recovery_handler = handler

    def set_process_notifier(
        self, notifier: Callable[[Check, Result], bool | None]
    ) -> None:
        self._process_notifier = notifier

    def set_incident_store(self, store: CollectorIncidentStore) -> None:
        """Persist collector-level incidents so a restart does not re-alert."""
        self._incident_store = store

    def set_site_observer(self, observer: SiteObserver) -> None:
        """Run the site connectivity observer beside check collection.

        The observer becomes a second task on the collector's portal, so it
        probes on its own cadence without ever blocking a check batch, and it
        is stopped together with the collector.
        """
        self._site_observer = observer

    @property
    def site_observer(self) -> SiteObserver | None:
        """The attached site connectivity observer, if any."""
        return self._site_observer

    # ---------- collector-level incidents ----------
    async def _incident_get(self, incident_key: str) -> CollectorIncident | None:
        store = self._incident_store
        async_impl = getattr(store, "_get_collector_incident_async", None)
        if async_impl is not None:
            return await async_impl(incident_key)
        return store.get_collector_incident(incident_key)

    async def _incident_claim(
        self,
        incident_key: str,
        *,
        now: int,
        reminder_seconds: int,
        payload: dict[str, Any] | None = None,
    ) -> CollectorIncidentAlert:
        store = self._incident_store
        async_impl = getattr(store, "_claim_collector_incident_alert_async", None)
        if async_impl is not None:
            return await async_impl(incident_key, now, reminder_seconds, payload)
        return store.claim_collector_incident_alert(
            incident_key,
            now=now,
            reminder_seconds=reminder_seconds,
            payload=payload,
        )

    async def _incident_close(self, incident_key: str) -> CollectorIncident | None:
        self._incident_retry_keys.discard(incident_key)
        store = self._incident_store
        async_impl = getattr(store, "_close_collector_incident_async", None)
        if async_impl is not None:
            return await async_impl(incident_key)
        return store.close_collector_incident(incident_key)

    def _incident_reminder_seconds(self, incident_key: str, default: int) -> int:
        """Retry sooner when the previous alert for this incident failed to send."""
        if incident_key in self._incident_retry_keys:
            return ABANDONED_BATCH_RETRY_SECONDS
        return default

    DELIVERY_PENDING_KEY = DELIVERY_PENDING_KEY

    async def _incident_acknowledge_delivery(
        self, incident_key: str, attempt: int
    ) -> bool:
        store = self._incident_store
        async_impl = getattr(
            store, "_acknowledge_collector_incident_delivery_async", None
        )
        try:
            if async_impl is not None:
                acknowledged: bool = await async_impl(incident_key, attempt)
                return acknowledged
            acknowledge = getattr(
                store, "acknowledge_collector_incident_delivery", None
            )
            if acknowledge is None:
                return False
            return bool(
                await to_thread.run_sync(
                    acknowledge, incident_key, attempt, abandon_on_cancel=False
                )
            )
        except Exception:
            logger.exception(
                "failed to acknowledge the delivery of incident %s", incident_key
            )
            return False

    async def _record_incident_send(
        self, incident_key: str, sent: bool, attempt: int
    ) -> None:
        """Record the delivery outcome of one claimed alert.

        The intent itself is written by ``claim_collector_incident_alert``
        inside the claim transaction, so a crash between the claim and the send
        leaves a durable retry obligation rather than a row that looks recently
        alerted. A failed send therefore writes nothing at all: the claim
        already recorded exactly the state a retry needs, and rewriting the
        payload here could only lose whatever has been stored since.

        A successful send is acknowledged through the repository, which
        compares the stored ``delivery_attempt`` and removes the markers in one
        transaction. Doing the compare here, then replacing the payload in a
        second call, let a claim granted in between lose both its intent and
        its payload.

        Args:
            incident_key: The incident that was alerted about.
            sent: Whether the notification was delivered.
            attempt: The ``alert_count`` the claim granted.
        """
        if not sent:
            self._incident_retry_keys.add(incident_key)
            return
        self._incident_retry_keys.discard(incident_key)
        await self._incident_acknowledge_delivery(incident_key, attempt)

    def _rehydrate_incident_retry_state(
        self, incident_key: str, existing: CollectorIncident | None
    ) -> None:
        """Restore the retry marker from persisted state after a restart."""
        if existing is None:
            return
        if existing.payload.get(self.DELIVERY_PENDING_KEY):
            self._incident_retry_keys.add(incident_key)

    async def _notify_collector_incident(
        self,
        *,
        incident_key: str,
        name: str,
        error_type: str,
        error_msg: str,
        alert_count: int,
        status: ResultStatusType = ResultStatus.ERROR,
        opsgate_ticket: bool = True,
    ) -> bool:
        """Send exactly one collector-scoped notification for an incident.

        Args:
            incident_key: Persisted identity of the incident.
            name: Human readable name shown in the message.
            error_type: Machine readable kind of the incident.
            error_msg: The message body.
            alert_count: How many alerts this incident has produced so far.
            status: Severity of the synthetic result.
            opsgate_ticket: When ``False``, no remediation ticket is opened for
                this message whatever its severity.

        Returns:
            Whether the notification was delivered. A literal ``False`` from
            the notifier is a failure; ``None`` (custom notifiers, mocks) is
            treated as delivered.
        """
        if self._process_notifier is None:
            logger.error("collector-wide notifier is not configured")
            return False
        check, result = build_incident_notification(
            incident_key=incident_key,
            name=name,
            error_type=error_type,
            error_msg=error_msg,
            status=status,
            opsgate_ticket=opsgate_ticket,
            alert_count=alert_count,
        )
        try:
            outcome = await to_thread.run_sync(
                self._process_notifier,
                check,
                result,
                abandon_on_cancel=False,
            )
        except Exception:
            logger.exception(
                "failed to send the collector incident notification for %s",
                incident_key,
            )
            return False
        return outcome is not False

    async def _reconcile_incidents_after_restart(self) -> None:
        """Close incidents that cannot outlive the process that opened them."""
        try:
            closed = await self._incident_close(COLLECTOR_PAUSED_INCIDENT_KEY)
        except Exception:
            logger.exception("failed to reconcile collector incidents on startup")
            return
        if closed is not None:
            logger.warning(
                "collector execution-paused incident opened at %s was resolved on "
                "startup after %s alert(s); the abandoned batch thread did not "
                "survive the restart",
                closed.opened_at,
                closed.alert_count,
            )

    @staticmethod
    def _merge_stale_batch_payload(
        existing: CollectorIncident | None, recovered: list[Check], now: int
    ) -> dict[str, Any]:
        previous = dict(existing.payload) if existing is not None else {}
        try:
            reclaimed = int(previous.get("reclaimed_count", 0))
            iterations = int(previous.get("iteration_count", 0))
        except (TypeError, ValueError):
            reclaimed, iterations = 0, 0
        sample = [
            check_id
            for check_id in previous.get("check_ids", [])
            if isinstance(check_id, int) and not isinstance(check_id, bool)
        ]
        for check in recovered:
            if (
                check.check_id not in sample
                and len(sample) < INCIDENT_CHECK_SAMPLE_LIMIT
            ):
                sample.append(check.check_id)
        return {
            "incident_type": "stale_processing_lease",
            "reclaimed_count": reclaimed + len(recovered),
            "iteration_count": iterations + 1,
            "check_ids": sample,
            "last_seen_at": now,
        }

    @staticmethod
    def _stale_batch_message(incident: CollectorIncident) -> str:
        payload = incident.payload
        count = payload.get("reclaimed_count", 0)
        iterations = payload.get("iteration_count", 0)
        sample = list(payload.get("check_ids", []))[:INCIDENT_MESSAGE_ID_LIMIT]
        try:
            window = max(
                0,
                int(payload.get("last_seen_at", incident.opened_at))
                - incident.opened_at,
            )
        except (TypeError, ValueError):
            window = 0
        listed = ", ".join(str(check_id) for check_id in sample) or "none recorded"
        if isinstance(count, int) and count > len(sample):
            listed += f" (+{count - len(sample)} more)"
        return (
            f"{count} check processing lease(s) expired and were reclaimed over "
            f"{window}s across {iterations} collector iteration(s). "
            f"Affected check ids: {listed}. "
            "Every affected check was released and rescheduled. This is one "
            "batch-level incident: lease recovery never pages per check."
        )

    async def _sync_stale_batch_incident(self, recovered: list[Check]) -> None:
        """Fold a burst of expired leases into one deduplicated incident."""
        incident_key = COLLECTOR_STALE_BATCH_INCIDENT_KEY
        now = int(current_epoch())
        try:
            if recovered:
                existing = await self._incident_get(incident_key)
                self._rehydrate_incident_retry_state(incident_key, existing)
                alert = await self._incident_claim(
                    incident_key,
                    now=now,
                    reminder_seconds=self._incident_reminder_seconds(
                        incident_key, STALE_BATCH_REMINDER_SECONDS
                    ),
                    payload=self._merge_stale_batch_payload(existing, recovered, now),
                )
                logger.warning(
                    "reclaimed %s expired check processing lease(s); tracked as a "
                    "single collector incident (%s alert(s) so far)",
                    len(recovered),
                    alert.incident.alert_count,
                )
                if alert.should_notify:
                    sent = await self._notify_collector_incident(
                        incident_key=incident_key,
                        name="Nyxmon collector (stale check leases)",
                        error_type="stale_processing_lease_batch",
                        error_msg=self._stale_batch_message(alert.incident),
                        alert_count=alert.incident.alert_count,
                    )
                    await self._record_incident_send(
                        incident_key, sent, alert.incident.alert_count
                    )
                return

            existing = await self._incident_get(incident_key)
            if existing is None:
                return
            self._rehydrate_incident_retry_state(incident_key, existing)

            # Retry a delivery that failed earlier. Without this, a one-off
            # stale batch whose first notification failed was never re-sent:
            # _record_incident_send() marked it for retry, but only the
            # `recovered` branch above ever claims an alert, and a one-off batch
            # produces no further reclaims. The incident then resolved silently
            # after STALE_BATCH_RESOLVE_AFTER_SECONDS having paged nobody.
            if incident_key in self._incident_retry_keys:
                alert = await self._incident_claim(
                    incident_key,
                    now=now,
                    reminder_seconds=self._incident_reminder_seconds(
                        incident_key, STALE_BATCH_REMINDER_SECONDS
                    ),
                )
                if alert.should_notify:
                    sent = await self._notify_collector_incident(
                        incident_key=incident_key,
                        name="Nyxmon collector (stale check leases)",
                        error_type="stale_processing_lease_batch",
                        error_msg=self._stale_batch_message(alert.incident),
                        alert_count=alert.incident.alert_count,
                    )
                    await self._record_incident_send(
                        incident_key, sent, alert.incident.alert_count
                    )
                    if not sent:
                        # Keep the incident open while delivery is still failing
                        # rather than resolving an alert nobody ever received.
                        return

            try:
                last_seen = int(
                    existing.payload.get("last_seen_at") or existing.opened_at
                )
            except (TypeError, ValueError):
                last_seen = existing.opened_at
            if now - last_seen < STALE_BATCH_RESOLVE_AFTER_SECONDS:
                return
            if incident_key in self._incident_retry_keys:
                # Never close an incident whose alert was never delivered.
                return
            await self._incident_close(incident_key)
            logger.info(
                "stale processing-lease incident resolved after %s reclaimed lease(s) "
                "and %s alert(s)",
                existing.payload.get("reclaimed_count", 0),
                existing.alert_count,
            )
        except Exception:
            logger.exception("failed to update the stale processing-lease incident")

    def _paused_batch_message(self, incident: CollectorIncident) -> str:
        payload = incident.payload
        size = payload.get("batch_size", 0)
        sample = list(payload.get("check_ids", []))[:INCIDENT_MESSAGE_ID_LIMIT]
        elapsed = max(0, int(current_epoch()) - incident.opened_at)
        listed = ", ".join(str(check_id) for check_id in sample)
        message = (
            "All new check executions are paused because an abandoned batch "
            f"thread is still running after {elapsed}s. The wedged batch holds "
            f"{size} check(s)"
        )
        if listed:
            message += f" (check ids: {listed})"
        return (
            message + ". Expired processing leases are still being reclaimed and "
            "rescheduled while execution stays paused."
        )

    async def _sync_paused_batch_incident(self) -> None:
        """Alert once for a wedged executor, then remind on elapsed time."""
        incident_key = COLLECTOR_PAUSED_INCIDENT_KEY
        try:
            alert = await self._incident_claim(
                incident_key,
                now=int(current_epoch()),
                reminder_seconds=self._incident_reminder_seconds(
                    incident_key, ABANDONED_BATCH_REMINDER_SECONDS
                ),
                payload={
                    "incident_type": "collector_execution_paused",
                    "batch_size": len(self._abandoned_batch_checks),
                    "check_ids": [
                        check.check_id
                        for check in self._abandoned_batch_checks[
                            :INCIDENT_CHECK_SAMPLE_LIMIT
                        ]
                    ],
                },
            )
            if not alert.should_notify:
                return
            logger.error(
                "abandoned check batch is still running; new executions are paused"
            )
            sent = await self._notify_collector_incident(
                incident_key=incident_key,
                name="Nyxmon collector (execution paused)",
                error_type="collector_execution_paused",
                error_msg=self._paused_batch_message(alert.incident),
                alert_count=alert.incident.alert_count,
            )
            await self._record_incident_send(
                incident_key, sent, alert.incident.alert_count
            )
        except Exception:
            logger.exception("failed to update the collector execution-paused incident")

    async def _resolve_paused_batch_incident(self) -> None:
        try:
            closed = await self._incident_close(COLLECTOR_PAUSED_INCIDENT_KEY)
        except Exception:
            logger.exception(
                "failed to resolve the collector execution-paused incident"
            )
            return
        if closed is not None:
            logger.info(
                "abandoned check batch finished; execution resumed and the "
                "collector incident was resolved after %s alert(s)",
                closed.alert_count,
            )

    async def _record_stale_check(self, check: Check) -> bool:
        """Record and reschedule one expired lease without alerting per check.

        The result is still persisted so the check's history shows why it has a
        gap, but it carries ``collector_internal`` so it can never become a
        per-check external notification: the endpoint was never observed, and
        reclaiming a batch of N checks must not page N times. The batch is
        reported once, at collector level, by
        :meth:`_sync_stale_batch_incident`.
        """
        try:
            stale_result = Result(
                check_id=check.check_id,
                status=ResultStatus.ERROR,
                data={
                    "error_type": "stale_processing_lease",
                    "error_msg": (
                        "Check processing lease expired; the previous worker "
                        "did not persist a result"
                    ),
                    "collector_internal": True,
                },
            )
            check.schedule_next_check()
            # A production bootstrap supplies an independently injected handler
            # with its own UnitOfWork. It must not share transaction state with
            # an abandoned ExecuteChecks handler that may still be running.
            handler = self._recovery_handler
            if handler is None:
                raise RuntimeError("lease recovery handler is not configured")
            await to_thread.run_sync(
                handler,
                AddCheckResult(
                    check_result=CheckResult(check=check, result=stale_result)
                ),
                abandon_on_cancel=False,
            )
            return True
        except Exception:
            logger.exception(
                "failed to record expired processing lease for check_id=%s",
                check.check_id,
            )
            return False

    async def _warn_unobserved_site_requirements(self) -> None:
        """Report checks whose single-path requirement nobody observes.

        Such a requirement is always met and can therefore never hold, which is
        almost certainly a misclassification. Reported once per check, at
        startup, so the mistake is visible instead of silently disabling the
        protection the check was classified for.
        """
        observer = self._site_observer
        if observer is None:
            return
        try:
            checks = await self._bus.uow.store.checks.list_async()
            observer.warn_unobserved_requirements(checks)
        except Exception:
            logger.exception("failed to check site dependencies against the probes")

    async def _recover_stale_leases(self, effective_lease: int) -> None:
        """Reclaim expired leases, record their results and sync the incident."""
        stale_checks: list[Check] = []
        for round_number in range(MAX_STALE_RECLAIM_ROUNDS):
            try:
                batch = await self._bus.uow.store.checks.reclaim_stale_checks_async(
                    effective_lease
                )
            except Exception:
                logger.exception("processing-lease reclaim failed")
                break
            if not batch:
                break
            stale_checks.extend(batch)
            if round_number == MAX_STALE_RECLAIM_ROUNDS - 1:
                logger.warning(
                    "reclaimed %s expired leases without draining the backlog; "
                    "the remainder is handled by the next collector iteration",
                    len(stale_checks),
                )

        recovered: list[Check] = []
        for check in stale_checks:
            if not check.disabled and await self._record_stale_check(check):
                recovered.append(check)
        await self._sync_stale_batch_incident(recovered)

    async def _collect_once(self) -> None:
        if not self._startup_incidents_reconciled:
            self._startup_incidents_reconciled = True
            await self._reconcile_incidents_after_restart()
            await self._warn_unobserved_site_requirements()
        effective_lease = processing_lease_seconds()
        configured_lease = effective_lease
        try:
            now = anyio.current_time()
            if now >= self._runtime_budget_refresh_at:
                all_checks = await self._bus.uow.store.checks.list_async()
                estimated_required_lease = max(
                    (
                        estimated_check_runtime_seconds(
                            check, self._runtime_estimate_warning_keys
                        )
                        for check in all_checks
                        if not check.disabled
                    ),
                    default=0,
                )
                if estimated_required_lease > MAX_DERIVED_PROCESSING_LEASE_SECONDS:
                    if self._last_lease_cap_warning != estimated_required_lease:
                        logger.warning(
                            "estimated maximum check runtime %ss exceeds the "
                            "derived lease ceiling %ss; clamping the estimate",
                            estimated_required_lease,
                            MAX_DERIVED_PROCESSING_LEASE_SECONDS,
                        )
                    self._last_lease_cap_warning = estimated_required_lease
                else:
                    self._last_lease_cap_warning = None
                self._cached_required_lease = min(
                    estimated_required_lease,
                    MAX_DERIVED_PROCESSING_LEASE_SECONDS,
                )
                refresh_interval = max(5.0, min(30.0, configured_lease / 2))
                self._runtime_budget_refresh_at = now + refresh_interval
            required_lease = self._cached_required_lease
            effective_lease = max(configured_lease, required_lease)
            warning_key = (configured_lease, required_lease)
            if required_lease > configured_lease:
                if self._last_lease_warning != warning_key:
                    logger.warning(
                        "configured processing lease %ss is below the estimated "
                        "maximum check runtime %ss; using %ss",
                        configured_lease,
                        required_lease,
                        effective_lease,
                    )
                self._last_lease_warning = warning_key
            else:
                self._last_lease_warning = None
        except Exception:
            logger.exception(
                "processing-lease runtime estimation failed; using the last safe budget"
            )
        effective_lease = max(configured_lease, self._cached_required_lease)
        # Reclaiming commits before the stale results and the batch alert are
        # written, so shutdown waits for recovery instead of cancelling it
        # halfway and losing that crash evidence.
        with anyio.CancelScope(shield=True):
            await self._recover_stale_leases(effective_lease)

        if self._abandoned_batch_done is not None:
            if not self._abandoned_batch_done.is_set():
                await self._sync_paused_batch_incident()
                return
            self._abandoned_batch_done = None
            self._abandoned_batch_checks = []
            await self._resolve_paused_batch_incident()

        if self._stop_requested.is_set():
            return
        # Capture every committed claim even if shutdown cancels this task
        # while SQLite is returning the newly claimed rows.
        with anyio.CancelScope(shield=True):
            checks = await self._bus.uow.store.checks.list_due_checks_async()
            self._active_batch_checks = checks
        if self._stop_requested.is_set():
            return
        logger.debug("due checks: %s", checks)
        if checks:
            # Abandon the wait after the effective lease so this collector can
            # keep reaping and scheduling even if an executor thread wedges.
            if self._batch_limiter is None:
                self._batch_limiter = anyio.CapacityLimiter(1)
            result_handling_budget = len(checks) * RESULT_HANDLING_BUDGET_SECONDS
            batch_deadline = effective_lease + result_handling_budget
            batch_done = threading.Event()

            def run_batch() -> None:
                try:
                    self._bus.handle(
                        ExecuteChecks(checks=checks, intake_stop=self._intake_stop)
                    )
                finally:
                    batch_done.set()

            with anyio.move_on_after(batch_deadline) as cancel_scope:
                await to_thread.run_sync(
                    run_batch,
                    abandon_on_cancel=True,
                    limiter=self._batch_limiter,
                )
            # A finished batch is no longer released at shutdown: a check whose
            # result could not be persisted keeps its lease and is reclaimed and
            # alerted after expiry like any other unrecorded execution. While
            # the batch is still running, shutdown releases all of its claims;
            # so it does for a batch that only ended because shutdown stopped
            # its intake and cancelled its unfinished checks.
            if not self._intake_stop.requested.is_set():
                self._active_batch_checks = []
            if cancel_scope.cancel_called:
                self._abandoned_batch_done = batch_done
                self._abandoned_batch_checks = checks
                logger.error(
                    "check batch exceeded its %ss execution/result deadline; "
                    "new executions are paused while lease recovery and alerts continue",
                    batch_deadline,
                )

    async def _async_start(self):
        if self._running:
            return
        if self._bus is None:
            raise ValueError(
                "Message bus is not set. Please set the message bus before starting the collector."
            )
        self._running = True
        try:
            async with anyio.create_task_group() as tasks:

                async def shutdown_deadline() -> None:
                    while not self._stop_requested.is_set():
                        await anyio.sleep(0.02)
                    if self._active_batch_checks or (
                        self._abandoned_batch_done is not None
                        and not self._abandoned_batch_done.is_set()
                    ):
                        await anyio.sleep(shutdown_grace_seconds())
                        # Stop executing checks, but record the results that
                        # finished within the grace period before the leases
                        # of the unfinished checks are released.
                        self._intake_stop.requested.set()
                        with anyio.move_on_after(SHUTDOWN_FLUSH_SECONDS):
                            while not self._intake_stop.drained.is_set():
                                await anyio.sleep(0.02)
                        if not self._intake_stop.drained.is_set():
                            logger.warning(
                                "results that finished during the shutdown grace "
                                "period were not all recorded within %ss; "
                                "releasing the remaining leases",
                                SHUTDOWN_FLUSH_SECONDS,
                            )
                    tasks.cancel_scope.cancel()

                tasks.start_soon(shutdown_deadline)
                while not self._stop_requested.is_set():
                    try:
                        await self._collect_once()
                    except Exception:
                        logger.exception("check collector iteration failed")
                    if not self._stop_requested.is_set():
                        await anyio.sleep(self.interval)
                # A previously abandoned batch also gets the grace period.
                while (
                    self._abandoned_batch_done is not None
                    and not self._abandoned_batch_done.is_set()
                ):
                    await anyio.sleep(0.02)
                tasks.cancel_scope.cancel()
        finally:
            self._running = False
            try:
                if self._stop_requested.is_set():
                    with anyio.CancelScope(shield=True):
                        await self._bus.uow.store.checks.release_claims_async(
                            self._active_batch_checks + self._abandoned_batch_checks
                        )
            except Exception:
                # Unreleased leases fall back to expiry recovery and its alert.
                logger.exception("failed to release check leases on shutdown")
            finally:
                self._shutdown_done.set()

    def start(self) -> None:
        if (
            self._thread is not Auto
            and self._thread is not None
            and self._thread.is_alive()
        ):
            return
        if self._bus is Auto or self._bus is None:
            raise ValueError("Message bus must be set before starting the collector")
        self._stop_requested.clear()
        self._shutdown_done.clear()
        self._intake_stop = IntakeStop()
        thread = threading.Thread(
            target=self._start_in_thread,
            daemon=True,  # Make it a daemon thread so it doesn't block program exit
        )
        thread.start()
        self._thread = thread
        logger.debug("check collector started!")

    def _start_in_thread(self) -> None:
        """Run the collector in a thread."""
        with self._portal_provider as portal:
            portal.start_task_soon(self._async_start)
            if self._site_observer is not None:
                # A second task on the same portal: the probe loop must never
                # block check collection, and there is exactly one of it per
                # process.
                portal.start_task_soon(self._site_observer.run)
            self._shutdown_done.wait()
            # Cancel runner/observer/cleaner portal tasks too. Executor threads
            # cannot be forcibly interrupted, but must not hold process exit.
            portal.call(portal.stop, True)

    def request_stop(self) -> None:
        """Stop admitting work; the collector task owns draining and release."""
        self._stop_requested.set()

    def stop(self):
        self.request_stop()
        if self._site_observer is not None:
            self._site_observer.stop()
        if self._thread is not Auto and self._thread is not None:
            # No fixed timeout: the collector task bounds batch draining by the
            # grace period, but an in-progress stale-lease recovery must finish
            # (its reclaim is already committed). The service manager's stop
            # timeout remains the backstop for a genuinely hung process.
            while not self._shutdown_done.wait(timeout=0.1):
                if not self._thread.is_alive():
                    raise RuntimeError(
                        "collector thread exited without releasing claims"
                    )
            # Portal cleanup can remain blocked inside an uninterruptible
            # executor. Its daemon threads must not extend the grace period.
            self._thread.join(timeout=0.1)
        logger.debug("check collector stopped!")
