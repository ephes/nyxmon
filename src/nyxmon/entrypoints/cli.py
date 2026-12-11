import argparse
import logging
import sys
import signal
from contextlib import AsyncExitStack
from pathlib import Path

import anyio
import uvloop

from nyxmon.adapters.cleaner import AsyncResultsCleaner, running_cleaner
from nyxmon.adapters.collector import AsyncCheckCollector, running_collector

from ..adapters.notification import AsyncTelegramNotifier, LoggingNotifier
from ..agent_lock import AgentLockHeld, acquire_agent_lock, agent_lock_path
from ..adapters.repositories import SqliteStore
from ..bootstrap import bootstrap
from ..startup_validation import validate_check_types

logger = logging.getLogger(__name__)

# Descriptor of the agent lock; kept open (and the lock held) until exit.
_agent_lock_fd: int | None = None


def setup_logging(log_level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, log_level),
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    # httpx logs complete request URLs at INFO. Telegram puts the bot token in
    # the URL path, so inheriting the worker's ordinary INFO level writes the
    # credential to journald on every notification request.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def _validate_timing(
    check_interval: int, cleanup_interval: int, retention_period: int
) -> None:
    maximum = 2**63 - 1
    for option, seconds in (
        ("--interval", check_interval),
        ("--cleanup-interval", cleanup_interval),
        ("--retention-period", retention_period),
    ):
        if type(seconds) is not int or not 1 <= seconds <= maximum:
            raise ValueError(
                f"{option} must be a whole number of seconds from 1 to {maximum}"
            )


async def run_monitoring_services(
    store,
    check_interval,
    cleanup_interval=3600,
    retention_period=86400,
    batch_size=1000,
    disable_cleaner=False,
    enable_telegram=False,
):
    """Async function to run the monitoring services (collector and cleaner)"""
    _validate_timing(check_interval, cleanup_interval, retention_period)
    if enable_telegram:
        notifier = AsyncTelegramNotifier()
        logger.info("Telegram notifications enabled")
    else:
        notifier = LoggingNotifier()

    # Create components
    collector = AsyncCheckCollector(interval=check_interval)

    if not disable_cleaner:
        cleaner = AsyncResultsCleaner(
            interval=cleanup_interval,
            retention_period=retention_period,
            batch_size=batch_size,
        )
    else:
        cleaner = None

    # Bootstrap creates the runner internally, but we need access to it for validation
    # Create runner explicitly so we can validate check types
    from anyio.from_thread import BlockingPortalProvider

    from ..adapters.runner import AsyncCheckRunner

    portal_provider = BlockingPortalProvider()
    runner = AsyncCheckRunner(portal_provider=portal_provider)

    bus = bootstrap(
        store=store,
        collector=collector,
        cleaner=cleaner,
        notifier=notifier,
        runner=runner,
        portal_provider=portal_provider,
    )

    # Validate that all persisted checks have registered executors
    # This catches configuration issues early before attempting to run checks
    from ..service_layer import UnitOfWork

    uow = UnitOfWork(store=store)
    await validate_check_types(uow, runner)

    # Register before starting background services so startup cannot leave a
    # window where SIGTERM uses the OS default and strands newly claimed work.
    with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(running_collector(bus))
            if cleaner is not None:
                await stack.enter_async_context(running_cleaner(bus))
            logger.info("Monitoring started with %ss check interval", check_interval)
            async for signum in signals:
                logger.info("Received signal %s, shutting down...", signum)
                collector.request_stop()
                break


def start_agent():
    """CLI entrypoint for starting the monitoring agent."""
    parser = argparse.ArgumentParser(description="Run the NyxMon monitoring agent")
    parser.add_argument("--db", required=True, help="Path to SQLite database file")
    parser.add_argument(
        "--interval", type=int, default=5, help="Check interval in seconds (default: 5)"
    )
    parser.add_argument(
        "--cleanup-interval",
        type=int,
        default=3600,
        help="Results cleanup interval in seconds (default: 3600 - 1 hour)",
    )
    parser.add_argument(
        "--retention-period",
        type=int,
        default=86400,
        help="Results retention period in seconds (default: 86400 - 24 hours)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1000,
        help=(
            "Number of old results deleted per batch; each cleanup run deletes "
            "batches until the expired backlog is gone (default: 1000)"
        ),
    )
    parser.add_argument(
        "--disable-cleaner",
        action="store_true",
        help="Disable the results cleaner",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Set the logging level (default: INFO)",
    )
    parser.add_argument(
        "--enable-telegram",
        action="store_true",
        help="Enable Telegram notifications (requires TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID env vars)",
    )

    args = parser.parse_args()

    try:
        _validate_timing(args.interval, args.cleanup_interval, args.retention_period)
    except ValueError as exc:
        parser.error(str(exc))

    # Configure logging
    setup_logging(args.log_level)

    # Validate database path
    db_path = Path(args.db)
    if not db_path.exists():
        logger.error(f"Database file not found: {db_path}")
        sys.exit(1)

    # One agent per database, Python or Rust (agent-rs/PLAN.md 3.6). The
    # descriptor stays open, and the lock held, until the process exits.
    global _agent_lock_fd
    try:
        _agent_lock_fd = acquire_agent_lock(db_path)
    except AgentLockHeld as exc:
        logger.error("another nyxmon agent holds %s; refusing to start", exc.path)
        sys.exit(1)
    except OSError as exc:
        logger.error("cannot take the agent lock %s: %s", agent_lock_path(db_path), exc)
        sys.exit(1)

    try:
        logger.info(f"Initializing monitoring services with database: {args.db}")
        store = SqliteStore(db_path=db_path)

        async def main():
            await run_monitoring_services(
                store,
                args.interval,
                cleanup_interval=args.cleanup_interval,
                retention_period=args.retention_period,
                batch_size=args.batch_size,
                disable_cleaner=args.disable_cleaner,
                enable_telegram=args.enable_telegram,
            )

        # Signal reception is explicit in run_monitoring_services.
        anyio.run(main, backend_options={"loop_factory": uvloop.new_event_loop})

    except KeyboardInterrupt:
        logger.info("Monitoring services stopped by user")
    except Exception:
        logger.exception("Error running monitoring services")
        sys.exit(1)


if __name__ == "__main__":
    start_agent()
