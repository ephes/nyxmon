"""Single-agent lock on a monitoring database.

Exactly one monitoring agent (Python or the Rust port in ``agent-rs/``) may
run against a database. Both take a non-blocking exclusive ``flock`` on
``<canonical db path>.agent.lock`` before writing to the database and hold it until the
process exits (agent-rs/PLAN.md section 3.6). ``start-agent`` only looks whether
the database is migrated before that. The lock is a separate file:
``flock`` on the database itself would interfere with SQLite's own locks.

Standard library only, so the Rust tests can load this module with a bare
``python3`` to prove both implementations exclude each other.
"""

from __future__ import annotations

import fcntl
import os
import stat
from pathlib import Path

LOCK_SUFFIX = ".agent.lock"


class AgentLockHeld(RuntimeError):
    """Another process holds the agent lock of the database."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"another nyxmon agent holds {path}; refusing to start")
        self.path = path


def agent_lock_path(db_path: str | os.PathLike[str]) -> Path:
    """Append the lock suffix to the supplied path. Acquisition passes the canonical path."""
    return Path(f"{os.fspath(db_path)}{LOCK_SUFFIX}")


def acquire_agent_lock(db_path: str | os.PathLike[str]) -> int:
    """Take the database lock and return its descriptor. Close it to release."""
    fd, _ = lock_agent_database(db_path)
    return fd


def lock_agent_database(db_path: str | os.PathLike[str]) -> tuple[int, Path]:
    """Lock the canonical database and return the descriptor and path for SQLite."""
    database = Path(os.path.realpath(db_path, strict=True))
    metadata = os.stat(db_path)  # also refuses a path the OS cannot traverse
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise OSError(f"database must be a regular file with one hard link: {database}")

    path = agent_lock_path(database)
    # Descriptors are non-inheritable by default (PEP 446).
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise AgentLockHeld(path) from None
    except BaseException:
        os.close(fd)
        raise
    return fd, database
