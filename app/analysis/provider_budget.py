"""Cross-process provider request-slot coordination via shared SQLite.

The FastAPI worker is the single authoritative reservation point for each
provider request: ``with_lease()`` acquires a slot before transmission and
cancels the request when the lease is no longer healthy. Reservations are
atomic (BEGIN IMMEDIATE) and expire automatically after a crash. The desktop
analysis queue applies only process-local pacing/concurrency
(``cloud_scheduler``); cloud embeddings and the worker use ``with_lease()``
through this same shared-database coordinator.

Every incoming key is normalised to one canonical provider-account key before
it reaches the reservation table, so all callers that bill the same provider
account share ONE budget:

* case chat (worker ``/generate``, ``cloud:<case_chat_connection_id>``),
* investigation planning (worker ``/generate`` raw mode, same connection), and
* cloud evidence analysis (worker ``/analysis/cloud-passage``,
  ``cloud:<analysis.cloud_connection_id>``)

  all resolve through the saved ``chat_connections`` entry: provider + normalised
  base URL + connection id. Selecting the same saved connection therefore
  shares a budget; two different saved connections (different API keys) keep
  separate budgets even at the same base URL.

* cloud embeddings (``app/ai/embeddings.py``) uses the global
  ``ollama.cloud_base_url``/``cloud_api_key`` pair, which is the legacy "cloud"
  connection. Its synthesised ``cloud:embedding:<endpoint-hash>`` key is mapped
  to that legacy connection when the endpoint matches, so embeddings and chat
  on the same account cannot oversubscribe it. Legacy workers that still send
  ``cloud:default`` are normalised to that same account key. An unrecognised
  key is still given a stable, bounded canonical identity - never an unlimited
  path.

Reservation coordination failures fail closed with
``ReservationUnavailableError`` (a ``LeaseLostError`` subclass, so the worker
returns a clear 503 instead of transmitting). If the budget is genuinely full,
callers wait only up to ``max_wait`` and then receive ``ReservationTimeoutError``
(also a ``LeaseLostError``), never an unrestricted request path.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from app.config import database_path, get_config

_RESERVATION_TTL_SECONDS = 120
_LEGACY_CLOUD_CONNECTION_ID = "cloud"  # matches settings_page.LEGACY_CLOUD_CONNECTION_ID
_EMBEDDING_PREFIX = "embedding:"


class LeaseLostError(RuntimeError):
    """The provider lease is no longer valid; local transmission was cancelled.

    Cancelling an outbound request stops only the local HTTP transmission. It
    is not confirmation that the remote provider stopped processing that
    request, so callers must preserve that distinction in what they report.
    """


class ReservationUnavailableError(LeaseLostError):
    """The shared reservation coordinator could not be used; no request was sent.

    Subclasses ``LeaseLostError`` so the worker's existing lease-loss handler
    turns it into an explicit 503 denial. It never becomes permission to issue
    an unrestricted request.
    """


class ReservationTimeoutError(LeaseLostError):
    """The canonical account budget stayed full for the whole wait window."""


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
    """Resolve the same SQLite database the GUI and worker use.

    The launcher/worker pass the authoritative path via ``IDFA_WORKER_DB_PATH``;
    the desktop process has no such variable, so it must derive the path from
    ``database.url`` (not ``app.data_dir``) to stay on one reservation table
    when ``DATABASE__URL`` or a custom database URL is configured.
    """
    import os
    configured = os.getenv("IDFA_WORKER_DB_PATH", "")
    if configured:
        # Match the worker's EVIDENCE_DB_PATH normalisation so both processes
        # open the exact same file, including "~" or relative path spellings.
        return Path(configured).expanduser().resolve()
    try:
        return database_path(get_config())
    except Exception:
        return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_endpoint(endpoint: str) -> str:
    """Canonical endpoint identity: scheme, host, port and trailing-slash free path.

    No credential is part of the key; only the network destination is. A bad
    or partial URL still gets a stable, lower-cased identity rather than an
    exception, because a malformed configured endpoint must not disable the
    budget coordinator.
    """
    value = str(endpoint or "").strip().rstrip("/")
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        if not parsed.scheme or not parsed.hostname:
            return value.casefold()
        port = f":{parsed.port}" if parsed.port is not None else ""
        path = parsed.path.rstrip("/")
        return f"{parsed.scheme.casefold()}://{parsed.hostname.casefold()}{port}{path}".casefold()
    except ValueError:
        return value.casefold()


def provider_account_key(
    provider: str, endpoint: str, account_hint: str | None = None
) -> str:
    """Canonical cross-process budget key for one provider account.

    Identity is the provider plus the normalised endpoint. ``account_hint`` is
    the explicit saved connection id: it is included so two connections with
    different API keys at the same endpoint keep separate budgets. Callers on
    the *same* account must pass the same hint (or no hint at all); that is how
    chat, evidence and embeddings converge on one key. The digest keeps any
    endpoint text out of the shared database column and logs.
    """
    identity = [
        str(provider or "").strip().casefold(),
        _normalize_endpoint(endpoint),
        str(account_hint).strip() if account_hint else "",
    ]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"acct:{hashlib.sha256(encoded).hexdigest()[:32]}"


def _saved_connections():
    try:
        return list(get_config().ollama.chat_connections or [])
    except Exception:
        return []


def _legacy_cloud_budget_key(endpoint: str | None = None) -> str:
    """Canonical key of the global legacy cloud account (id ``"cloud"``).

    Desktop Settings and AI Analysis name this account ``"cloud"`` (chat,
    planning and embeddings), while older workers still send ``"default"``.
    Routing all three spellings through this helper keeps one billed account on
    exactly one reservation budget.
    """
    legacy = next(
        (item for item in _saved_connections() if item.id == _LEGACY_CLOUD_CONNECTION_ID),
        None,
    )
    if legacy is not None:
        return provider_account_key(legacy.provider, legacy.base_url, legacy.id)
    resolved = endpoint if endpoint is not None else str(
        get_config().ollama.cloud_base_url or ""
    ).strip().rstrip("/")
    return provider_account_key("openai", resolved, _LEGACY_CLOUD_CONNECTION_ID)


def _canonical_budget_key(provider_key: str) -> str:
    """Map any producer's key to the canonical provider-account key.

    Accepts the historical ``cloud:<connection_id>`` keys used by the worker
    and by cloud embeddings. ``cloud:default`` is an alias of the legacy
    global ``cloud:cloud``/embedding account, not a separate budget. Unknown
    producers stay on a stable bounded key; there is no "unlimited" sentinel.
    """
    raw = str(provider_key or "").strip()
    if not raw.startswith("cloud:"):
        return provider_account_key("", "", raw)
    connection_id = raw.split(":", 1)[1].strip()
    connections = _saved_connections()
    if connection_id.startswith(_EMBEDDING_PREFIX):
        digest = connection_id[len(_EMBEDDING_PREFIX):]
        endpoint = str(get_config().ollama.cloud_base_url or "").strip().rstrip("/")
        if digest == hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:16]:
            # Cloud embeddings use the global cloud endpoint/key, i.e. the
            # legacy "cloud" connection. Prefer that connection's identity so
            # embeddings and chat on one account share the same budget.
            return _legacy_cloud_budget_key(endpoint)
        return provider_account_key("openai", "", connection_id)
    # Legacy global cloud chat/planning: the trusted desktop side names this
    # account "cloud"; older workers still send "default". Both spellings must
    # share the embedding account's budget, not sit in an isolated bucket.
    if connection_id in {"default", _LEGACY_CLOUD_CONNECTION_ID}:
        return _legacy_cloud_budget_key()
    for connection in connections:
        if connection.id == connection_id:
            return provider_account_key(connection.provider, connection.base_url, connection.id)
    # Unknown connection: isolated but still strictly bounded by the same
    # reservation table (never an unlimited path).
    return provider_account_key("", "", connection_id)


def reserve_slot(provider_key: str, limit: int, ttl_seconds: int = _RESERVATION_TTL_SECONDS) -> str | None:
    """Atomically reserve one slot. Returns an owner token, or None if full.

    Coordination failures (missing database/table, lock or I/O error) raise
    ``ReservationUnavailableError`` so callers fail closed; None means only
    that the canonical account budget is genuinely at its limit.
    """
    path = _database_path()
    if path is None or not path.exists():
        raise ReservationUnavailableError(
            "Cloud slot reservation lease database is unavailable; apply migration 020"
        )
    canonical = _canonical_budget_key(provider_key)
    owner = uuid.uuid4().hex
    expires = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
    try:
        conn = sqlite3.connect(str(path), timeout=10.0)
    except sqlite3.Error as exc:
        raise ReservationUnavailableError(
            "Cloud slot reservation lease database could not be opened"
        ) from exc
    try:
        conn.execute("BEGIN IMMEDIATE")
        # Purge expired reservations before counting this account's slots.
        conn.execute(
            "DELETE FROM cloud_slot_reservations WHERE expires_at < ?", (_now().isoformat(),)
        )
        count = conn.execute(
            "SELECT COUNT(*) FROM cloud_slot_reservations WHERE provider_key = ?",
            (canonical,),
        ).fetchone()[0]
        if count >= max(1, limit):
            conn.rollback()
            return None
        conn.execute(
            "INSERT INTO cloud_slot_reservations(provider_key, owner_id, expires_at) VALUES (?, ?, ?)",
            (canonical, owner, expires),
        )
        conn.commit()
        return owner
    except sqlite3.Error as exc:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise ReservationUnavailableError(
            "Cloud slot reservation lease table is unavailable; apply migration 020"
        ) from exc
    finally:
        conn.close()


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
    """Count unexpired slots for the canonical account key (diagnostics only)."""
    path = _database_path()
    if path is None or not path.exists():
        return 0
    canonical = _canonical_budget_key(provider_key)
    try:
        conn = sqlite3.connect(str(path), timeout=5.0)
        try:
            return conn.execute(
                "SELECT COUNT(*) FROM cloud_slot_reservations WHERE provider_key = ? AND expires_at >= ?",
                (canonical, _now().isoformat()),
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
    transmitting under an unverified lease. ``reserve_slot`` now fails closed
    with ``ReservationUnavailableError`` on coordination errors; only a genuine
    full budget is retried up to ``max_wait``.
    """
    limit = max(1, min(int(get_config().analysis.cloud_max_concurrency or 2), 8))
    deadline = time.monotonic() + max_wait
    owner = None
    renew_task = None
    health = health or LeaseHealth()
    try:
        while True:
            # Propagates ReservationUnavailableError immediately: a broken
            # coordinator must never degrade into an unlimited request path.
            owner = reserve_slot(provider_key, limit)
            if owner is not None:
                break
            if time.monotonic() >= deadline:
                raise ReservationTimeoutError(
                    "Provider request lease budget exhausted; no reservation became available"
                )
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
        try:
            if renew_task is not None:
                # Cancel first so the renewal coroutine issues no further
                # UPDATE, then let it unwind before the row is deleted. Shield
                # that wait: cancellation of the owning task may interrupt the
                # outer await, but the nested finally still releases the slot.
                renew_task.cancel()
                await asyncio.shield(
                    asyncio.gather(renew_task, return_exceptions=True)
                )
        finally:
            if owner is not None:
                release_slot(owner)


async def with_lease(provider_key: str, action, *, max_wait: float = 30.0):
    """Run ``action`` only while its provider lease stays healthy.

    The action is cancelled as soon as the renewal task reports lost
    ownership, expiry, repeated renewal failure or database unavailability,
    including when the action completed in the same wait batch. On every exit
    path - normal completion, lease loss, or cancellation of the owning task -
    both children are cancelled and awaited to completion before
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
            if watcher in done:
                # The watcher completes only when lease health is lost. Raise
                # even if the action also finished in this same wait batch: a
                # reply obtained under a lost lease must not be reported as a
                # success. The finally block still cancels and awaits the
                # action before the slot is released. Cancelling an outbound
                # HTTP request stops only our local transmission - it does NOT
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
