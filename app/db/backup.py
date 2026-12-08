"""Consistent copies of the case database.

Copying the file directly misses whatever is still in the write-ahead log, so
every copy goes through SQLite's backup API.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from pathlib import Path

from app.config import database_path

BUSY_TIMEOUT_SECONDS = 15


def copy_sqlite_database(source: Path, destination: Path) -> None:
    """Snapshot ``source`` into ``destination``, even while it is open."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + BUSY_TIMEOUT_SECONDS

    def give_up_when_stuck(*_progress) -> None:
        # Without this a locked destination is retried forever.
        if time.monotonic() > deadline:
            raise sqlite3.OperationalError("database is busy; close other work and try again")

    source_conn = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    try:
        target_conn = sqlite3.connect(str(destination))
        try:
            source_conn.backup(target_conn, progress=give_up_when_stuck)
        finally:
            target_conn.close()
    finally:
        source_conn.close()


def backup_database(destination: str | Path) -> None:
    """Write a complete copy of the case database to ``destination``."""
    live, destination = database_path(), Path(destination)
    if destination.resolve() == live.resolve():
        raise ValueError("Choose a file other than the database itself")
    copy_sqlite_database(live, destination)


def _is_idfa_database(path: Path) -> bool:
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return False
            return connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cases'"
            ).fetchone() is not None
        finally:
            connection.close()
    except sqlite3.DatabaseError:
        return False


def restore_database(source: str | Path) -> Path:
    """Replace the case database with ``source``.

    Returns the copy taken of the database as it was just before.
    """
    live, source = database_path(), Path(source)
    if source.resolve() == live.resolve() or not _is_idfa_database(source):
        raise ValueError("That file is not an IDFA database backup")
    stamp = f"{datetime.now():%Y%m%d-%H%M%S-%f}"
    safety = live.with_name(f"{live.stem}.pre-restore-{stamp}{live.suffix}")
    copy_sqlite_database(live, safety)
    copy_sqlite_database(source, live)
    return safety
