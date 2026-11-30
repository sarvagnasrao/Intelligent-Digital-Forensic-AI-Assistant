"""Cross-process provider request-slot coordination via shared SQLite.

Both the desktop GUI and the FastAPI worker reserve slots in the same
application database, so their combined in-flight provider requests cannot
exceed the configured budget. Reservations are atomic (BEGIN IMMEDIATE) and
expire automatically after a crash.
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import get_config

_RESERVATION_TTL_SECONDS = 120


def _database_path() -> Path | None:
    """Resolve the shared application database path."""
    import os
    configured = os.getenv("IDFA_WORKER_DB_PATH", "")
    if configured:
        return Path(configured)
    config = get_config()
    try:
        return Path(config.app.data_dir) / "idfa.db"
    except Exception:
        return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def reserve_slot(provider_key: str, limit: int, ttl_seconds: int = _RESERVATION_TTL_SECONDS) -> str | None:
    """Atomically reserve one provider slot. Returns an owner token, or None."""
    path = _database_path()
    if path is None or not path.exists():
        return None
    owner = uuid.uuid4().hex
    expires = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
    try:
        conn = sqlite3.connect(str(path), timeout=10.0)
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Purge expired reservations.
            conn.execute("DELETE FROM cloud_slot_reservations WHERE expires_at < ?", (_now().isoformat(),))
            count = conn.execute(
                "SELECT COUNT(*) FROM cloud_slot_reservations WHERE provider_key = ?",
                (provider_key,),
            ).fetchone()[0]
            if count >= limit:
                conn.rollback()
                return None
            conn.execute(
                "INSERT INTO cloud_slot_reservations(provider_key, owner_id, expires_at) VALUES (?, ?, ?)",
                (provider_key, owner, expires),
            )
            conn.commit()
            return owner
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def release_slot(owner: str) -> None:
    """Release a reservation by owner token."""
    path = _database_path()
    if path is None or not path.exists():
        return
    try:
        conn = sqlite3.connect(str(path), timeout=10.0)
        try:
            conn.execute("DELETE FROM cloud_slot_reservations WHERE owner_id = ?", (owner,))
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass


def renew_slot(owner: str, ttl_seconds: int = _RESERVATION_TTL_SECONDS) -> bool:
    """Renew a reservation's lease. Returns True if renewal succeeded."""
    path = _database_path()
    if path is None or not path.exists():
        return False
    expires = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
    try:
        conn = sqlite3.connect(str(path), timeout=10.0)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM cloud_slot_reservations WHERE expires_at < ?", (_now().isoformat(),))
            result = conn.execute(
                "UPDATE cloud_slot_reservations SET expires_at = ? WHERE owner_id = ?",
                (expires, owner),
            )
            conn.commit()
            return result.rowcount > 0
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def active_count(provider_key: str) -> int:
    path = _database_path()
    if path is None or not path.exists():
        return 0
    try:
        conn = sqlite3.connect(str(path), timeout=5.0)
        try:
            return conn.execute(
                "SELECT COUNT(*) FROM cloud_slot_reservations WHERE provider_key = ? AND expires_at >= ?",
                (provider_key, _now().isoformat()),
            ).fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return 0


def _table_exists() -> bool:
    path = _database_path()
    if path is None or not path.exists():
        return False
    try:
        conn = sqlite3.connect(str(path), timeout=5.0)
        try:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='cloud_slot_reservations'"
            ).fetchone()
            return row is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


@asynccontextmanager
async def provider_slot(provider_key: str, *, max_wait: float = 30.0):
    """Reserve a cross-process provider slot with bounded fair waiting and
    automatic lease renewal while the slot is held."""
    limit = max(1, min(int(get_config().analysis.cloud_max_concurrency or 2), 8))
    deadline = time.monotonic() + max_wait
    owner = None
    renew_task = None
    try:
        while True:
            owner = reserve_slot(provider_key, limit)
            if owner is not None:
                break
            # If the table is missing, reserve_slot returns None and active_count
            # is 0 — detect this and raise an actionable error.
            if active_count(provider_key) == 0 and not _table_exists():
                raise RuntimeError(
                    "Cloud slot reservation table is unavailable; apply migration 020"
                )
            if time.monotonic() >= deadline:
                raise TimeoutError("Provider request budget exhausted")
            await asyncio.sleep(0.25)
        # Start lease renewal background task.
        async def _renew():
            # A single transient SQLite failure must not permanently stop lease
            # renewal. Retry a bounded number of times and keep blocking calls
            # off the event loop.
            failures = 0
            while True:
                await asyncio.sleep(max(1, _RESERVATION_TTL_SECONDS // 3))
                try:
                    renewed = await asyncio.to_thread(renew_slot, owner)
                except Exception:  # noqa: BLE001 - renewal must never crash the run
                    renewed = False
                if renewed:
                    failures = 0
                    continue
                failures += 1
                if failures >= 3:
                    break
        renew_task = asyncio.ensure_future(_renew())
        yield owner
    finally:
        if renew_task is not None:
            renew_task.cancel()
        if owner is not None:
            release_slot(owner)
