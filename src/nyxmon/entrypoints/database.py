"""Checks the command line tools run on the database before they use it."""

import sqlite3
from contextlib import closing
from pathlib import Path


MIGRATE_HINT = (
    "`manage.py migrate` (in a NyxMon checkout: `uv run src/django/manage.py migrate`)"
)


class DatabaseNotReady(Exception):
    """The database file is missing or has not been migrated."""


def read_services(db_path: Path) -> dict[int, str]:
    """Return the names of all services by id from a migrated database.

    Django's migrations own the schema. The repositories create missing tables
    themselves, which on an empty database makes the later ``migrate`` fail
    with "table already exists", so the command line tools call this first.

    Args:
        db_path: The SQLite database file; it is only read.

    Raises:
        DatabaseNotReady: If the file does not exist or lacks NyxMon's tables.
    """
    if not db_path.exists():
        raise DatabaseNotReady(
            f"file not found; check the path, or create the database with {MIGRATE_HINT}"
        )
    # "rw" never creates a file, but unlike "ro" it can roll back the journal a
    # crashed process left behind.
    uri = f"{db_path.resolve().as_uri()}?mode=rw"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        tables = {
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if not {"service", "health_check"} <= tables:
            raise DatabaseNotReady(f"it has no NyxMon tables; first run {MIGRATE_HINT}")
        return dict(db.execute("SELECT id, name FROM service ORDER BY id"))
