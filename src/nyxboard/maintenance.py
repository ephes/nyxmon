"""Maintenance windows: hold a service's alerts for a bounded time.

A maintenance window is built on the agent's existing per-check
``notification_suppression`` (see docs/configuration.md): starting a window
writes a marked suppression block into every check of the chosen services
that has no suppression block of its own. The block's URL points at this
app's stateless endpoint ``/maintenance/until/<epoch>/``, which answers
``{"last_status": "running"}`` until that second and ``"finished"`` from
then on. While it says ``running`` the agent stores warning and error
results with ``notification_suppressed`` evidence and sends nothing, and such
results do not count toward the consecutive-failure threshold. Once the window
has expired or was ended, the next failing results count again and alert as
usual: a service that is still broken after the window is reported, not
swallowed.

The window therefore fails open in every direction: an expired block left
behind suppresses nothing, an unreachable endpoint suppresses nothing, and a
check that already has its own suppression block (backup grace windows, apt
maintenance) keeps it and is reported as not covered.

Writes compare the stored ``data`` text before replacing it, so a concurrent
dashboard edit or deploy upsert is never overwritten; such a check is retried
and, if it keeps changing, reported as skipped.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.db import connection

#: Key inside the suppression block that marks it as a maintenance window.
MARKER = "maintenance_window"
#: Longest window a single start may open.
MAX_SECONDS = 24 * 60 * 60
#: Longest grace an end may leave in place.
MAX_GRACE_SECONDS = 60 * 60
#: Fetch timeout of the agent for the loopback endpoint.
FETCH_TIMEOUT_SECONDS = 3
MAX_REASON_CHARS = 80
#: Compare-and-swap attempts per check before it is reported as skipped.
WRITE_ATTEMPTS = 3

_REASON = re.compile(r"^[^\x00-\x1f\x7f-\x9f]+$")


class MaintenanceError(ValueError):
    """An invalid maintenance request; nothing was written."""


def validate_reason(reason: str) -> str:
    """Return a stripped reason or raise for an empty, long or control-bearing one."""
    text = reason.strip()
    if not text or len(text) > MAX_REASON_CHARS or not _REASON.match(text):
        raise MaintenanceError(
            f"reason must be 1 to {MAX_REASON_CHARS} printable characters"
        )
    return text


def endpoint_url(until: int) -> str:
    """Return the loopback URL the agent fetches for a window ending at ``until``."""
    base = str(settings.NYXBOARD_MAINTENANCE_BASE_URL).rstrip("/")
    return f"{base}/maintenance/until/{until}/"


def endpoint_payload(until: int, now: int) -> dict[str, Any]:
    """Return what the endpoint serves: ``running`` strictly before ``until``."""
    return {
        "last_status": "running" if now < until else "finished",
        "until_epoch": until,
    }


def suppression_block(window_id: str, until: int, reason: str) -> dict[str, Any]:
    """Return the ``notification_suppression`` object a window writes."""
    return {
        "url": endpoint_url(until),
        "timeout": FETCH_TIMEOUT_SECONDS,
        "reason": f"maintenance window: {reason}",
        MARKER: {"id": window_id, "until": until, "reason": reason},
    }


def window_of(data: Any) -> dict[str, Any] | None:
    """Return the marker of a window block in check ``data``, else ``None``."""
    if not isinstance(data, dict):
        return None
    block = data.get("notification_suppression")
    if not isinstance(block, dict):
        return None
    marker = block.get(MARKER)
    if (
        isinstance(marker, dict)
        and isinstance(marker.get("id"), str)
        and isinstance(marker.get("until"), int)
        and not isinstance(marker.get("until"), bool)
    ):
        return marker
    return None


@dataclass(frozen=True, slots=True)
class CheckRow:
    check_id: int
    check_name: str
    service_name: str
    raw: str


@dataclass(slots=True)
class Report:
    window_id: str = ""
    until: int = 0
    changed: list[str] = field(default_factory=list)
    covered: list[str] = field(default_factory=list)
    own_suppression: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    missing_services: list[str] = field(default_factory=list)


def _rows(service_names: Iterable[str] | None) -> tuple[list[CheckRow], list[str]]:
    """Return the checks of the named services (all when ``None``) and unknown names."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, name FROM service")
        services = {name.casefold(): (sid, name) for sid, name in cursor.fetchall()}
        missing: list[str] = []
        if service_names is None:
            wanted = [sid for sid, _ in services.values()]
        else:
            wanted = []
            for name in service_names:
                found = services.get(name.strip().casefold())
                if found is None:
                    missing.append(name)
                elif found[0] not in wanted:
                    wanted.append(found[0])
        if not wanted:
            return [], missing
        marks = ",".join("%s" for _ in wanted)
        cursor.execute(
            "SELECT hc.id, hc.name, s.name, hc.data FROM health_check hc "
            f"JOIN service s ON s.id = hc.service_id WHERE s.id IN ({marks}) "
            "ORDER BY s.name, hc.name, hc.id",
            wanted,
        )
        rows = [
            CheckRow(cid, cname, sname, raw or "") for cid, cname, sname, raw in cursor
        ]
    return rows, missing


def unknown_services(service_names: Iterable[str]) -> list[str]:
    """Return the names that match no service (case-insensitively)."""
    return _rows(list(service_names))[1]


def _reload(check_id: int) -> str | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT data FROM health_check WHERE id = %s", [check_id])
        row = cursor.fetchone()
    return None if row is None else (row[0] or "")


def _swap(check_id: int, old_raw: str, new_data: dict[str, Any]) -> bool:
    """Replace ``data`` only while it still holds ``old_raw``."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE health_check SET data = %s WHERE id = %s AND data = %s",
            [json.dumps(new_data), check_id, old_raw],
        )
        return cursor.rowcount == 1


def _label(row: CheckRow) -> str:
    return f"{row.service_name} / {row.check_name} (check {row.check_id})"


def _apply(row: CheckRow, change, report: Report) -> None:
    """Run ``change(data)`` on a check with compare-and-swap retries.

    ``change`` returns ``(new_data, bucket)``: ``new_data`` is ``None`` when
    nothing is written, ``bucket`` the report list the check belongs to.
    """
    raw: str | None = row.raw
    for _ in range(WRITE_ATTEMPTS):
        if raw is None:
            return  # deleted meanwhile
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            report.skipped.append(_label(row))
            return
        new_data, bucket = change(data)
        if new_data is None:
            if bucket is not None:
                bucket.append(_label(row))
            return
        if _swap(row.check_id, raw, new_data):
            report.changed.append(_label(row))
            if bucket is not None:
                bucket.append(_label(row))
            return
        raw = _reload(row.check_id)
    report.skipped.append(_label(row))


def start(
    service_names: list[str] | None,
    seconds: int,
    reason: str,
    now: int,
    window_id: str | None = None,
) -> Report:
    """Open a window over the services' checks; ``None`` means every service.

    A check that already carries a later-ending window keeps it (and its id);
    an earlier-ending window is replaced. Overlapping deploys therefore end up
    with the longest window, and only its owner's ``end`` clears it.
    """
    if not 60 <= seconds <= MAX_SECONDS:
        raise MaintenanceError(f"duration must be 60 to {MAX_SECONDS} seconds")
    reason = validate_reason(reason)
    window_id = window_id or secrets.token_hex(4)
    until = now + seconds
    report = Report(window_id=window_id, until=until)
    rows, report.missing_services = _rows(service_names)
    block = suppression_block(window_id, until, reason)

    def change(data: Any):
        if not isinstance(data, dict):
            return None, report.skipped
        marker = window_of(data)
        if marker is not None and marker["until"] >= until:
            return None, report.covered
        if marker is None and data.get("notification_suppression") is not None:
            return None, report.own_suppression
        return {**data, "notification_suppression": block}, report.covered

    for row in rows:
        _apply(row, change, report)
    return report


def end(
    service_names: list[str] | None,
    now: int,
    window_id: str | None = None,
    grace_seconds: int = 0,
) -> Report:
    """End windows on the services' checks (``None``: every service).

    With ``window_id`` only blocks of that window are ended, so a deploy that
    finishes first cannot end a longer window another deploy holds. Without a
    grace the block is removed; with one it is shortened to ``now + grace``
    (never lengthened).
    """
    if not 0 <= grace_seconds <= MAX_GRACE_SECONDS:
        raise MaintenanceError(f"grace must be 0 to {MAX_GRACE_SECONDS} seconds")
    report = Report(window_id=window_id or "")
    rows, report.missing_services = _rows(service_names)
    new_until = now + grace_seconds

    def change(data: Any):
        marker = window_of(data)
        if marker is None or (window_id is not None and marker["id"] != window_id):
            return None, None
        if grace_seconds == 0 or marker["until"] <= now:
            rest = {k: v for k, v in data.items() if k != "notification_suppression"}
            return rest, None
        if marker["until"] <= new_until:
            return None, None
        block = suppression_block(marker["id"], new_until, str(marker.get("reason")))
        return {**data, "notification_suppression": block}, None

    for row in rows:
        _apply(row, change, report)
    return report


def prune(now: int) -> Report:
    """Remove window blocks that expired; they suppress nothing any more."""
    report = Report()
    rows, _ = _rows(None)

    def change(data: Any):
        marker = window_of(data)
        if marker is None or marker["until"] > now:
            return None, None
        rest = {k: v for k, v in data.items() if k != "notification_suppression"}
        return rest, None

    for row in rows:
        if MARKER in row.raw:
            _apply(row, change, report)
    return report


@dataclass(frozen=True, slots=True)
class ActiveWindow:
    window_id: str
    until: int
    reason: str
    service_name: str
    check_name: str
    check_id: int


def active(now: int) -> list[ActiveWindow]:
    """Return every check under a window that has not expired."""
    found = []
    rows, _ = _rows(None)
    for row in rows:
        if MARKER not in row.raw:
            continue
        try:
            marker = window_of(json.loads(row.raw))
        except json.JSONDecodeError:
            continue
        if marker is not None and marker["until"] > now:
            found.append(
                ActiveWindow(
                    marker["id"],
                    marker["until"],
                    str(marker.get("reason", "")),
                    row.service_name,
                    row.check_name,
                    row.check_id,
                )
            )
    return found
