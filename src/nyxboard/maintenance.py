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

One check can be under several windows at once (a deploy inside a longer
manual window). The marker keeps every open window (``windows``: id, end,
reason); the block's URL and the marker's top-level ``id``/``until`` follow
the window that ends last. Ending one window removes only its entry, so the
others keep holding the check.

The window therefore fails open in every direction: an expired block left
behind suppresses nothing, an unreachable endpoint suppresses nothing, and a
check that already has its own suppression block (backup grace windows, apt
maintenance) keeps it and is reported as not covered.

Writes compare the stored ``data`` text and the check's service before
replacing the data, so a concurrent dashboard edit, move or deploy upsert is
never overwritten; such a check is retried and, if it keeps changing or left
the service, reported as skipped.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable, Iterable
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

Window = dict[str, Any]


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


_STORED_URL = re.compile(r"^(?P<base>.+)/maintenance/until/[0-9]{1,12}/$")


def endpoint_url(until: int, base: str | None = None) -> str:
    """Return the URL the agent fetches for a window ending at ``until``.

    ``base`` defaults to ``NYXBOARD_MAINTENANCE_BASE_URL``; an existing block
    keeps the base it was written with.
    """
    root = (base or str(settings.NYXBOARD_MAINTENANCE_BASE_URL)).rstrip("/")
    return f"{root}/maintenance/until/{until}/"


def _stored_base(data: dict[str, Any]) -> str | None:
    block = data.get("notification_suppression")
    url = block.get("url") if isinstance(block, dict) else None
    found = _STORED_URL.match(url) if isinstance(url, str) else None
    return found.group("base") if found else None


def endpoint_payload(until: int, now: int) -> dict[str, Any]:
    """Return what the endpoint serves: ``running`` strictly before ``until``."""
    return {
        "last_status": "running" if now < until else "finished",
        "until_epoch": until,
    }


def _is_epoch(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_window(entry: Any) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and _is_epoch(entry.get("until"))
    )


def suppression_block(windows: list[Window], base: str | None = None) -> dict[str, Any]:
    """Return the ``notification_suppression`` object for open ``windows``."""
    last = max(windows, key=lambda w: (w["until"], w["id"]))
    return {
        "url": endpoint_url(last["until"], base),
        "timeout": FETCH_TIMEOUT_SECONDS,
        "reason": f"maintenance window: {last['reason']}",
        MARKER: {
            "id": last["id"],
            "until": last["until"],
            "reason": last["reason"],
            "windows": sorted(windows, key=lambda w: (w["until"], w["id"])),
        },
    }


def window_of(data: Any) -> dict[str, Any] | None:
    """Return the marker of a window block in check ``data``, else ``None``."""
    if not isinstance(data, dict):
        return None
    block = data.get("notification_suppression")
    if not isinstance(block, dict):
        return None
    marker = block.get(MARKER)
    return marker if _valid_window(marker) else None


def windows_of(marker: dict[str, Any]) -> list[Window]:
    """Return the windows a marker holds (one for a marker without a list)."""
    listed = marker.get("windows")
    if isinstance(listed, list):
        found = [
            {"id": w["id"], "until": w["until"], "reason": str(w.get("reason", ""))}
            for w in listed
            if _valid_window(w)
        ]
        if found:
            return found
    return [
        {
            "id": marker["id"],
            "until": marker["until"],
            "reason": str(marker.get("reason", "")),
        }
    ]


def _without_block(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k != "notification_suppression"}


def _with_windows(
    data: dict[str, Any], windows: list[Window], keep_base: bool = True
) -> dict[str, Any]:
    """``data`` holding ``windows`` (none: without a block). With ``keep_base``
    an existing block keeps the endpoint base it was written with."""
    if not windows:
        return _without_block(data)
    base = _stored_base(data) if keep_base else None
    return {**data, "notification_suppression": suppression_block(windows, base)}


@dataclass(frozen=True, slots=True)
class CheckRow:
    check_id: int
    check_name: str
    service_id: int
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
    """Return the checks of the named services (all when ``None``) and unknown names.

    Service names are not unique: a name selects every service row with it.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, name FROM service")
        services: dict[str, list[int]] = {}
        for sid, name in cursor.fetchall():
            services.setdefault(name.casefold(), []).append(sid)
        missing: list[str] = []
        if service_names is None:
            wanted = [sid for ids in services.values() for sid in ids]
        else:
            wanted = []
            for name in service_names:
                found = services.get(name.strip().casefold())
                if found is None:
                    missing.append(name)
                    continue
                wanted.extend(sid for sid in found if sid not in wanted)
        if not wanted:
            return [], missing
        marks = ",".join("%s" for _ in wanted)
        cursor.execute(
            "SELECT hc.id, hc.name, s.id, s.name, hc.data FROM health_check hc "
            f"JOIN service s ON s.id = hc.service_id WHERE s.id IN ({marks}) "
            "ORDER BY s.name, hc.name, hc.id",
            wanted,
        )
        rows = [
            CheckRow(cid, cname, sid, sname, raw or "")
            for cid, cname, sid, sname, raw in cursor
        ]
    return rows, missing


def unknown_services(service_names: Iterable[str]) -> list[str]:
    """Return the names that match no service (case-insensitively)."""
    return _rows(list(service_names))[1]


def _reload(row: CheckRow) -> str | None:
    """The check's current data, or ``None`` once it is gone or left its service."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT data FROM health_check WHERE id = %s AND service_id = %s",
            [row.check_id, row.service_id],
        )
        found = cursor.fetchone()
    return None if found is None else (found[0] or "")


def _swap(row: CheckRow, old_raw: str, new_data: dict[str, Any]) -> bool:
    """Replace ``data`` only while it still holds ``old_raw`` in the same service."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE health_check SET data = %s "
            "WHERE id = %s AND service_id = %s AND data = %s",
            [json.dumps(new_data), row.check_id, row.service_id, old_raw],
        )
        return cursor.rowcount == 1


def _label(row: CheckRow) -> str:
    return f"{row.service_name} / {row.check_name} (check {row.check_id})"


Change = Callable[[dict[str, Any]], tuple[dict[str, Any] | None, list[str] | None]]


def _apply(row: CheckRow, change: Change, report: Report) -> None:
    """Run ``change(data)`` on a check with compare-and-swap retries.

    ``change`` returns ``(new_data, bucket)``: ``new_data`` is ``None`` when
    nothing is written, ``bucket`` the report list the check belongs to. A
    stored JSON ``null`` is an empty configuration, as the agent reads it.
    """
    raw: str | None = row.raw
    for _ in range(WRITE_ATTEMPTS):
        if raw is None:
            report.skipped.append(_label(row))  # deleted or moved meanwhile
            return
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            report.skipped.append(_label(row))
            return
        if data is None:
            data = {}
        if not isinstance(data, dict):
            report.skipped.append(_label(row))
            return
        new_data, bucket = change(data)
        if new_data is None:
            if bucket is not None:
                bucket.append(_label(row))
            return
        if _swap(row, raw, new_data):
            report.changed.append(_label(row))
            if bucket is not None:
                bucket.append(_label(row))
            return
        raw = _reload(row)
    report.skipped.append(_label(row))


def _open(windows: list[Window], now: int) -> list[Window]:
    return [w for w in windows if w["until"] > now]


def start(
    service_names: list[str] | None,
    seconds: int,
    reason: str,
    now: int,
    window_id: str | None = None,
) -> Report:
    """Open a window over the services' checks; ``None`` means every service.

    The window joins any other open window on a check; the block follows the
    one that ends last. Starting a window id again sets its end anew.
    """
    if not 60 <= seconds <= MAX_SECONDS:
        raise MaintenanceError(f"duration must be 60 to {MAX_SECONDS} seconds")
    reason = validate_reason(reason)
    window_id = window_id or secrets.token_hex(4)
    until = now + seconds
    report = Report(window_id=window_id, until=until)
    rows, report.missing_services = _rows(service_names)
    entry = {"id": window_id, "until": until, "reason": reason}

    def change(data: dict[str, Any]):
        marker = window_of(data)
        if marker is None and data.get("notification_suppression") is not None:
            return None, report.own_suppression
        others = [] if marker is None else windows_of(marker)
        windows = [w for w in _open(others, now) if w["id"] != window_id] + [entry]
        new_data = _with_windows(data, windows, keep_base=False)
        if new_data == data:
            return None, report.covered
        return new_data, report.covered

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

    With ``window_id`` only that window ends; other open windows on a check
    keep holding it. Without one every window on the checks ends. Without a
    grace the window's entry is removed (and the block with the last one);
    with a grace it is shortened to ``now + grace`` (never lengthened).
    """
    if not 0 <= grace_seconds <= MAX_GRACE_SECONDS:
        raise MaintenanceError(f"grace must be 0 to {MAX_GRACE_SECONDS} seconds")
    report = Report(window_id=window_id or "")
    rows, report.missing_services = _rows(service_names)
    new_until = now + grace_seconds

    def change(data: dict[str, Any]):
        marker = window_of(data)
        if marker is None:
            return None, None
        windows = windows_of(marker)
        if window_id is not None and all(w["id"] != window_id for w in windows):
            return None, None
        kept: list[Window] = []
        for w in windows:
            if window_id is None or w["id"] == window_id:
                if grace_seconds == 0:
                    continue
                w = {**w, "until": min(w["until"], new_until)}
            kept.append(w)
        new_data = _with_windows(data, _open(kept, now))
        return (None, None) if new_data == data else (new_data, None)

    for row in rows:
        _apply(row, change, report)
    return report


def prune(now: int) -> Report:
    """Drop expired windows; a block whose windows all expired is removed."""
    report = Report()
    rows, _ = _rows(None)

    def change(data: dict[str, Any]):
        marker = window_of(data)
        if marker is None:
            return None, None
        windows = windows_of(marker)
        still_open = _open(windows, now)
        if len(still_open) == len(windows):
            return None, None  # nothing expired: leave the block as it is
        return _with_windows(data, still_open), None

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
    """Return every open window on every check."""
    found = []
    rows, _ = _rows(None)
    for row in rows:
        if MARKER not in row.raw:
            continue
        try:
            marker = window_of(json.loads(row.raw))
        except json.JSONDecodeError:
            continue
        if marker is None:
            continue
        for w in _open(windows_of(marker), now):
            found.append(
                ActiveWindow(
                    w["id"],
                    w["until"],
                    w["reason"],
                    row.service_name,
                    row.check_name,
                    row.check_id,
                )
            )
    return found
