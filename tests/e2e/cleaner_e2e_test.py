import pytest
import os
import sqlite3
import json
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anyio
import aiosqlite

from nyxmon.bootstrap import bootstrap
from nyxmon.adapters.repositories import SqliteStore
from nyxmon.adapters.repositories.sqlite_repo import SqliteResultRepository
from nyxmon.adapters.cleaner import AsyncResultsCleaner, running_cleaner
from nyxmon.devdata import create_test_results


@pytest.fixture
def test_db_path(tmp_path):
    db_path = tmp_path / "test_cleaner.sqlite"
    yield db_path
    # Clean up
    if os.path.exists(db_path):
        os.unlink(db_path)


@pytest.fixture
def populated_db(test_db_path):
    """Create a test database with some results of different ages"""
    # Create the SQLite repository
    repo = SqliteResultRepository(db_path=test_db_path)

    # Generate test data using the devdata module
    test_results = create_test_results(num_recent=5, num_old=5, num_very_old=5)

    # Initialize the database and create schema by using the repository's schema creation method
    async def init_schema():
        async with aiosqlite.connect(test_db_path) as db:
            await repo._ensure_schema(db)

    # Run the async function to initialize the schema
    anyio.run(init_schema)

    # Now connect to populate with our test data
    conn = sqlite3.connect(test_db_path)
    cursor = conn.cursor()

    # Insert the results with appropriate timestamps. The repository stamps
    # rows with SQLite's datetime('now'), which is UTC.
    now = datetime.now(timezone.utc)
    recent_time = now - timedelta(minutes=10)
    old_time = now - timedelta(hours=25)
    very_old_time = now - timedelta(hours=48)

    # Add results with different timestamps
    for result in test_results["recent"]:
        cursor.execute(
            "INSERT INTO check_result (id, health_check_id, status, data, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                result.result_id,
                result.check_id,
                result.status,
                json.dumps(result.data),
                recent_time.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )

    for result in test_results["old"]:
        cursor.execute(
            "INSERT INTO check_result (id, health_check_id, status, data, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                result.result_id,
                result.check_id,
                result.status,
                json.dumps(result.data),
                old_time.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )

    for result in test_results["very_old"]:
        cursor.execute(
            "INSERT INTO check_result (id, health_check_id, status, data, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                result.result_id,
                result.check_id,
                result.status,
                json.dumps(result.data),
                very_old_time.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )

    conn.commit()
    conn.close()

    return test_db_path


@pytest.fixture
def run_cycles(monkeypatch):
    """Run the cleaner in its thread until it has finished some cycles.

    The cleaner looks for a stop once a second and after each interval, and
    ``stop()`` waits up to two seconds for that. Here both waits end as soon as
    the cleaner is stopped; the interval still separates two cycles.
    """

    @asynccontextmanager
    async def run(bus, cleaner, cycles):
        finished = threading.Semaphore(0)
        original = cleaner.run_cleanup_cycle

        async def counted_cycle():
            deleted = await original()
            finished.release()
            return deleted

        async def sleep(seconds):
            deadline = anyio.current_time() + seconds
            while seconds != cleaner.interval or cleaner._running:
                remaining = deadline - anyio.current_time()
                if remaining <= 0:
                    return await anyio.sleep(0)
                await anyio.sleep(min(remaining, 0.01))

        monkeypatch.setattr(cleaner, "run_cleanup_cycle", counted_cycle)
        monkeypatch.setattr(
            "nyxmon.adapters.cleaner.anyio", SimpleNamespace(sleep=sleep)
        )
        monkeypatch.setattr(
            "nyxmon.adapters.cleaner.time",
            SimpleNamespace(sleep=lambda seconds: time.sleep(0.01)),
        )
        async with running_cleaner(bus):
            for _ in range(cycles):
                assert await anyio.to_thread.run_sync(finished.acquire, True, 30)
            yield
        assert not cleaner._thread.is_alive()

    return run


@pytest.mark.anyio
async def test_cleaner_integration(populated_db, run_cycles):
    """Test that the cleaner correctly removes old results via command handlers"""
    # Set up the store with the populated database
    store = SqliteStore(db_path=populated_db)

    # Create a cleaner with a very short interval for testing
    cleaner = AsyncResultsCleaner(
        interval=0.05,  # Run every 0.05 seconds
        retention_period=24 * 60 * 60,  # 24 hours retention
        batch_size=1000,
    )

    # Bootstrap the system
    bus = bootstrap(store=store, cleaner=cleaner)

    # Verify initial state
    conn = sqlite3.connect(populated_db)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM check_result")
    initial_count = cursor.fetchone()[0]
    assert initial_count == 15  # Should have 15 total records
    conn.close()

    # Run the cleaner until its second cycle is over
    async with run_cycles(bus, cleaner, cycles=2):
        pass

    # Verify that old records were deleted
    conn = sqlite3.connect(populated_db)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM check_result")
    final_count = cursor.fetchone()[0]

    # Should have only kept the 5 recent records
    assert final_count == 5

    # Verify that only recent records remain
    cursor.execute("SELECT id FROM check_result ORDER BY id")
    remaining_ids = [row[0] for row in cursor.fetchall()]

    # Should only have IDs 1-5 (the recent records)
    assert set(remaining_ids) == set(range(1, 6))

    conn.close()


def _count_results(db_path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM check_result").fetchone()[0]
    finally:
        conn.close()


@pytest.mark.anyio
async def test_cleaner_drains_all_batches_in_one_cycle(populated_db, run_cycles):
    """A small batch size no longer limits how much one cycle deletes."""
    store = SqliteStore(db_path=populated_db)
    cleaner = AsyncResultsCleaner(
        interval=3600,  # only the first cycle runs during the test
        retention_period=24 * 60 * 60,
        batch_size=2,
    )
    bus = bootstrap(store=store, cleaner=cleaner)

    async with run_cycles(bus, cleaner, cycles=1):
        pass

    # All 10 expired rows are gone after one cycle of five 2-row batches.
    assert _count_results(populated_db) == 5


@pytest.mark.anyio
async def test_cleaner_cycle_stops_at_batch_cap(populated_db, run_cycles):
    """The per-cycle cap bounds one cycle; the rest waits for the next."""
    store = SqliteStore(db_path=populated_db)
    cleaner = AsyncResultsCleaner(
        interval=3600,
        retention_period=24 * 60 * 60,
        batch_size=2,
        max_batches_per_cycle=2,
    )
    bus = bootstrap(store=store, cleaner=cleaner)

    async with run_cycles(bus, cleaner, cycles=1):
        pass

    # Two batches of two rows: 4 of the 10 expired rows deleted.
    assert _count_results(populated_db) == 11
