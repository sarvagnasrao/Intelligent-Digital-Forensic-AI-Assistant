"""Cross-process provider request-slot coordination via shared SQLite.

The FastAPI worker is the single authoritative reservation point for each
provider request: ``with_lease()`` acquires a slot before transmission and
cancels the request when the lease is no longer healthy. The desktop only
applies process-local concurrency and pacing (``cloud_scheduler``); it never
reserves a slot here. One provider request therefore consumes exactly one
cross-process lease and is never double-counted. Reservations are atomic
(BEGIN IMMEDIATE) and expire automatically after a crash.
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import get_config

_RESERVATION_TTL_SECONDS = 120


class LeaseLostError(RuntimeError):
    """The provider lease is no longer valid; local transmission was cancelled.

    Cancelling an outbound request stops only the local HTTP transmission. It
    is not confirmation that the remote provider stopped processing that
    request, so callers must preserve that distinction in what they report.
    """


@dataclass
class LeaseHealth:
    """Shared signal between the renewal task and the owning provider request."""

    healthy: bool = True
    reason: str | None = None
    event: asyncio.Event = field(default_factory=asyncio.Event)

    def mark_unhealthy(self, reason: str) -> None:
        if self.healthy:
            self.healthy = False
            self.reason = reason
            self.event.set()

    def check(self) -> None:
        if not self.healthy:
            raise LeaseLostError(self.reason or "Provider reservation lease is no longer valid")

    async def wait_unhealthy(self) -> None:
        await self.event.wait()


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


def lease_exists(owner: str) -> bool:
    """True when the owner's reservation row still exists and is unexpired."""
    path = _database_path()
    if path is None or not path.exists():
        return False
    try:
        conn = sqlite3.connect(str(path), timeout=5.0)
        try:
            row = conn.execute(
                "SELECT expires_at FROM cloud_slot_reservations WHERE owner_id = ?",
                (owner,),
            ).fetchone()
            if row is None:
                return False
            return str(row[0]) >= _now().isoformat()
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
async def provider_slot(
    provider_key: str, *, max_wait: float = 30.0, health: LeaseHealth | None = None
):
    """Reserve a cross-process provider slot with bounded fair waiting and
    automatic lease renewal while the slot is held.

    ``health`` is shared with the owning request: if renewal fails, ownership is
    lost, the lease expires or the shared database disappears, it is marked
    unhealthy and its event is set so an in-flight request can stop instead of
    transmitting under an unverified lease.
    """
    limit = max(1, min(int(get_config().analysis.cloud_max_concurrency or 2), 8))
    deadline = time.monotonic() + max_wait
    owner = None
    renew_task = None
    health = health or LeaseHealth()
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
            # A single transient SQLite failure must not silently stop renewal.
            # Lost ownership, expiry or a missing table is decisive immediately:
            # a request must not keep transmitting under a stale lease. Only
            # repeated failures where ownership is still intact are tolerated.
            failures = 0
            while True:
                await asyncio.sleep(max(1, _RESERVATION_TTL_SECONDS // 3))
                try:
                    renewed = await asyncio.to_thread(renew_slot, owner)
                except Exception:  # noqa: BLE001 - reported via lease health
                    renewed = False
                if renewed:
                    failures = 0
                    continue
                failures += 1
                try:
                    table_ok = await asyncio.to_thread(_table_exists)
                    owns_lease = await asyncio.to_thread(lease_exists, owner)
                except Exception:  # noqa: BLE001 - reported via lease health
                    table_ok, owns_lease = False, False
                if not table_ok:
                    health.mark_unhealthy("shared provider reservation database is unavailable")
                    return
                if not owns_lease:
                    health.mark_unhealthy("provider reservation ownership was lost or expired")
                    return
                if failures >= 3:
                    health.mark_unhealthy("provider reservation lease renewal repeatedly failed")
                    return

        renew_task = asyncio.ensure_future(_renew())
        yield owner
    finally:
        if renew_task is not None:
            renew_task.cancel()
            # Let the renewal coroutine actually unwind before the reservation
            # row is deleted; a renewal still in flight must not resurrect a
            # lease after it has been released.
            await asyncio.gather(renew_task, return_exceptions=True)
        if owner is not None:
            release_slot(owner)


async def with_lease(provider_key: str, action, *, max_wait: float = 30.0):
    """Run ``action`` only while its provider lease stays healthy.

    The action is cancelled as soon as the renewal task reports lost
    ownership, expiry, repeated renewal failure or database unavailability.
    On every exit path - normal completion, lease loss, or cancellation of the
    owning task - both children are cancelled and awaited to completion before
    ``provider_slot`` releases the authoritative reservation. No provider
    request can therefore still be transmitting after its slot is freed, and
    an owning-task cancellation leaves no orphan request or lease behind.
    """
    health = LeaseHealth()
    async with provider_slot(provider_key, max_wait=max_wait, health=health):
        health.check()
        task = asyncio.ensure_future(action())
        watcher = asyncio.ensure_future(health.wait_unhealthy())
        try:
            done, _ = await asyncio.wait(
                {task, watcher}, return_when=asyncio.FIRST_COMPLETED
            )
            if watcher in done and task not in done:
                # The lease went unhealthy while the request was in flight.
                # Cancel local transmission here; the finally block awaits it
                # before the slot is released. Cancelling an outbound HTTP
                # request stops only our local transmission - it does NOT
                # confirm the remote provider stopped processing it - so the
                # reported error must say exactly that.
                raise LeaseLostError(
                    f"{health.reason or 'Provider lease lost during transmission'}: "
                    "local provider transmission was cancelled; "
                    "remote processing is not confirmed stopped"
                )
            return await task
        finally:
            # Runs on normal completion, lease loss and cancellation of the
            # owning task alike. Cancel and AWAIT both children so local
            # provider work and the health watcher have actually finished
            # before provider_slot's finally releases the reservation.
            watcher.cancel()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, watcher, return_exceptions=True)
