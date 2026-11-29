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

_RESERVATION_TTL_SECONDS = 180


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


@asynccontextmanager
async def provider_slot(provider_key: str, *, max_wait: float = 30.0):
    """Reserve a cross-process provider slot with bounded fair waiting."""
    limit = max(1, min(int(get_config().analysis.cloud_max_concurrency or 2), 8))
    deadline = time.monotonic() + max_wait
    owner = None
    try:
        while True:
            owner = reserve_slot(provider_key, limit)
            if owner is not None:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Provider request budget exhausted")
            await asyncio.sleep(0.25)
        yield owner
    finally:
        if owner is not None:
            release_slot(owner)
