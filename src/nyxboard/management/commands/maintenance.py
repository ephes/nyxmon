"""Start, end and list maintenance windows (see ``nyxboard.maintenance``).

While a window is open the agent stores the services' warning and error
results but sends no Telegram message or OpsGate ticket for them; afterwards a
service that is still failing alerts as usual.

Usage:
    python manage.py maintenance start --service NAME [--service NAME ...] \\
        --minutes 30 --reason "deploy homepage"
    python manage.py maintenance start --all --minutes 20 --reason "reboot"
    python manage.py maintenance end --id WINDOW_ID
    python manage.py maintenance end --service NAME
    python manage.py maintenance list

``start`` prints ``window=<id> until=<epoch>`` first; pass that id to ``end``
so a deploy only ends its own window. Service names match case-insensitively.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

from django.core.management.base import BaseCommand, CommandError, CommandParser

from nyxboard import maintenance
from nyxboard.maintenance import MaintenanceError, Report


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Command(BaseCommand):
    help = "Start, end or list maintenance windows that hold a service's alerts."

    def add_arguments(self, parser: CommandParser) -> None:
        sub = parser.add_subparsers(dest="action", required=True)

        def scope(p: CommandParser) -> None:
            p.add_argument(
                "--service",
                action="append",
                default=[],
                metavar="NAME",
                help="Nyxmon service name (repeatable).",
            )
            p.add_argument("--all", action="store_true", help="Every service.")
            p.add_argument(
                "--ignore-missing",
                action="store_true",
                help="Warn about unknown service names instead of failing.",
            )

        start = sub.add_parser("start", help="Open a window.")
        scope(start)
        start.add_argument("--minutes", type=int, required=True)
        start.add_argument("--reason", required=True)
        start.add_argument("--id", dest="window_id", default=None)

        end = sub.add_parser("end", help="End a window now (or after a grace).")
        scope(end)
        end.add_argument("--id", dest="window_id", default=None)
        end.add_argument("--grace-seconds", type=int, default=0)

        sub.add_parser("list", help="Show open windows.")

    def handle(self, *args, **options) -> None:
        action = options["action"]
        now = int(time.time())
        try:
            if action == "list":
                self._list(now)
                return
            services = self._scope(options, action)
            if services is not None and not options["ignore_missing"]:
                missing = maintenance.unknown_services(services)
                if missing:
                    raise MaintenanceError("unknown service(s): " + ", ".join(missing))
            maintenance.prune(now)
            if action == "start":
                window_id = options["window_id"]
                if window_id is not None and not window_id.isalnum():
                    raise MaintenanceError("--id must be letters and digits")
                report = maintenance.start(
                    services,
                    options["minutes"] * 60,
                    options["reason"],
                    now,
                    window_id=window_id,
                )
                self.stdout.write(f"window={report.window_id} until={report.until}")
                self.stdout.write(f"Window open until {_iso(report.until)}.")
            else:
                report = maintenance.end(
                    services,
                    now,
                    window_id=options["window_id"],
                    grace_seconds=options["grace_seconds"],
                )
                self.stdout.write(f"Ended on {len(report.changed)} check(s).")
        except MaintenanceError as err:
            raise CommandError(str(err)) from err
        self._report(report)

    def _scope(self, options, action: str) -> list[str] | None:
        names = [name for name in options["service"] if name.strip()]
        if options["all"] and names:
            raise CommandError("use either --service or --all")
        if options["all"]:
            return None
        if names:
            return names
        if action == "end" and options["window_id"]:
            return None
        raise CommandError("name at least one --service, or --all")

    def _report(self, report: Report) -> None:
        if report.window_id and report.covered:
            self.stdout.write(f"Covered checks: {len(report.covered)}")
        for label in report.own_suppression:
            self.stdout.write(f"not covered (own suppression): {label}")
        for label in report.skipped:
            self.stderr.write(f"skipped (data changed or unreadable): {label}")
        if report.missing_services:
            # Only reachable with --ignore-missing (checked before writing).
            self.stderr.write(
                "unknown service(s): " + ", ".join(report.missing_services)
            )

    def _list(self, now: int) -> None:
        windows = maintenance.active(now)
        if not windows:
            self.stdout.write("No open maintenance window.")
            return
        for window in windows:
            self.stdout.write(
                f"{window.window_id} until {_iso(window.until)} "
                f"{window.service_name} / {window.check_name} "
                f"(check {window.check_id}): {window.reason}"
            )
