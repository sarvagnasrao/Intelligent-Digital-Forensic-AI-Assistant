"""Serial processing coordinator, independent of Qt, databases and model clients.

Nothing executes until a caller explicitly approves and runs a plan. Callers
must enforce case permissions before creating/approving plans and supply trusted
completed prerequisites for the exact scope/settings in use. This module does
not verify those assertions or implement authentication.

Callbacks own their transactions. This service never opens, commits or rolls
back a database transaction; it only records the outcome a callback reports.
A stage marked ``completed`` means its callback returned normally, not that
this service verified any side effect. Cancellation is cooperative: it cannot
undo a committed batch, it is observed between stages and through the
``StageContext.is_cancel_requested`` probe supplied to callbacks.

LIMITATION: plans, approvals, progress and errors exist only in this service
instance's memory. They are NOT a durable queue, audit trail or crash recovery
mechanism. A failed or interrupted run can be retried with ``run()``; already
completed stages are skipped, and ``StageContext.attempt`` / ``prior_error`` let
a callback make its own committed work idempotent. Nothing here survives
process exit; durable recovery belongs to the caller (for example
``ExaminationService.mark_interrupted_jobs()``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from threading import RLock
from types import MappingProxyType
from typing import Any
from uuid import uuid4


class Stage(StrEnum):
    VERIFY = "verify"
    EXTRACT = "extract"
    INDEX = "index"
    ANALYZE = "analyze"
    BRIEFING = "briefing"


STAGES = tuple(Stage)
PERSISTENCE_LIMITATION = "In-memory only; runs and approvals are lost on process exit."
_RETRYABLE_STATUSES = frozenset({"interrupted", "failed"})


def _freeze(value: Any) -> Any:
    """Snapshot JSON-shaped settings without retaining mutable caller objects."""
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("Snapshot keys must be strings")
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError("Scope and settings must contain JSON-shaped values")


def _never_cancelled() -> bool:
    """Default probe for StageContext instances built outside a live run."""
    return False


@dataclass(frozen=True)
class StageProgress:
    stage: Stage
    status: str = "pending"
    error: str | None = None
    blocked_by: tuple[Stage, ...] = ()
    attempt: int = 0


@dataclass(frozen=True)
class RunSnapshot:
    run_id: str
    actor_id: str | int
    scope: Mapping[str, Any]
    settings: Mapping[str, Any]
    selected_stages: tuple[Stage, ...]
    completed_prerequisites: tuple[Stage, ...]
    created_at: datetime
    status: str
    stages: tuple[StageProgress, ...]
    approved_by: str | int | None = None
    approved_at: datetime | None = None
    cancel_requested: bool = False
    persistence_limitation: str = PERSISTENCE_LIMITATION
    note: str | None = None

    @property
    def progress(self) -> float:
        """Fraction of selected stages successfully completed (0..1)."""
        return sum(stage.status == "completed" for stage in self.stages) / len(self.stages)


@dataclass(frozen=True)
class StageContext:
    run_id: str
    stage: Stage
    actor_id: str | int
    approved_by: str | int
    scope: Mapping[str, Any]
    settings: Mapping[str, Any]
    attempt: int = 1
    prior_error: str | None = None
    is_cancel_requested: Callable[[], bool] = _never_cancelled


StageCallback = Callable[[StageContext], None]


@dataclass
class _Run:
    snapshot: RunSnapshot
    executing: bool = False
    attempts: dict[Stage, int] = field(default_factory=dict)
    prior_errors: dict[Stage, str] = field(default_factory=dict)


class ProcessingService:
    """Own an ephemeral registry; execute injected callbacks serially.

    ``run`` blocks its calling thread. A UI should call it on its own worker
    thread and poll ``get`` for progress; ``cancel`` is safe from another thread.
    Callbacks signal failure by raising an Exception; return values are ignored.
    There are no default callbacks, model calls, timers or automatic execution.

    ``run`` resumes a run whose status is ``interrupted`` or ``failed``: stages
    already marked ``completed`` are not executed again, so a caller that already
    committed their work does not duplicate it. Callbacks should consult
    ``StageContext.attempt`` / ``prior_error`` and their own durable progress to
    make a retried stage idempotent. Cancellation is observed at stage boundaries
    and through ``StageContext.is_cancel_requested`` inside a long callback.
    """

    def __init__(self, callbacks: Mapping[Stage | str, StageCallback]):
        self._callbacks = {Stage(stage): callback for stage, callback in callbacks.items()}
        if not all(callable(callback) for callback in self._callbacks.values()):
            raise TypeError("Stage callbacks must be callable")
        self._runs: dict[str, _Run] = {}
        self._lock = RLock()

    def create_plan(
        self,
        *,
        actor_id: str | int,
        scope: Mapping[str, Any],
        settings: Mapping[str, Any],
        selected_stages: Iterable[Stage | str],
        completed_prerequisites: Iterable[Stage | str] = (),
    ) -> RunSnapshot:
        self._validate_actor(actor_id)
        selected = set(map(Stage, selected_stages))
        completed = set(map(Stage, completed_prerequisites))
        if not selected:
            raise ValueError("Select at least one stage")
        if selected & completed:
            raise ValueError("Selected stages cannot also be completed prerequisites")
        snapshot = RunSnapshot(
            run_id=uuid4().hex,
            actor_id=actor_id,
            scope=_freeze(scope),
            settings=_freeze(settings),
            selected_stages=tuple(stage for stage in STAGES if stage in selected),
            completed_prerequisites=tuple(stage for stage in STAGES if stage in completed),
            created_at=datetime.now(UTC),
            status="awaiting_approval",
            stages=tuple(StageProgress(stage) for stage in STAGES if stage in selected),
        )
        with self._lock:
            self._runs[snapshot.run_id] = _Run(snapshot)
        return snapshot

    @staticmethod
    def _validate_actor(actor_id: str | int) -> None:
        if isinstance(actor_id, bool) or not isinstance(actor_id, (str, int)):
            raise ValueError("An initiating/approving actor ID is required")
        if not str(actor_id).strip():
            raise ValueError("An initiating/approving actor ID is required")

    def get(self, run_id: str) -> RunSnapshot:
        with self._lock:
            return self._runs[run_id].snapshot

    def _update(self, run: _Run, **changes: Any) -> RunSnapshot:
        run.snapshot = replace(run.snapshot, **changes)
        return run.snapshot

    def approve(self, run_id: str, *, approved_by: str | int) -> RunSnapshot:
        self._validate_actor(approved_by)
        with self._lock:
            run = self._runs[run_id]
            if run.snapshot.status != "awaiting_approval":
                raise ValueError("Only a pending plan can be approved")
            return self._update(
                run, status="approved", approved_by=approved_by, approved_at=datetime.now(UTC)
            )

    def cancel(self, run_id: str) -> RunSnapshot:
        with self._lock:
            run = self._runs[run_id]
            if run.snapshot.status in {"completed", "failed", "blocked", "cancelled"}:
                return run.snapshot
            self._update(run, cancel_requested=True)
            if not run.executing:
                self._finish_pending(run, "cancelled")
            return run.snapshot

    def _finish_pending(self, run: _Run, status: str) -> RunSnapshot:
        stages = tuple(
            replace(stage, status=status) if stage.status == "pending" else stage
            for stage in run.snapshot.stages
        )
        return self._update(run, status=status, stages=stages)

    def _cancel_probe(self, run: _Run) -> Callable[[], bool]:
        """Thread-safe predicate a running callback can poll for cancellation."""
        def probe() -> bool:
            with self._lock:
                return run.snapshot.cancel_requested

        return probe

    @staticmethod
    def _requeue(stages: tuple[StageProgress, ...]) -> tuple[StageProgress, ...]:
        """Prepare a new attempt without discarding completed stage outcomes."""
        return tuple(
            replace(item, status="pending", error=None, blocked_by=(), attempt=0)
            if item.status in {"running", "failed", "blocked", "cancelled"}
            else item
            for item in stages
        )

    def recover_interrupted_runs(self) -> tuple[RunSnapshot, ...]:
        """Reconcile runs left ``running`` without an executing thread.

        A stale run belongs to a callback that exited without publishing a
        terminal status. Completed stages are retained; the stage that was in
        flight returns to ``pending`` so a retry re-executes it rather than
        claiming success for work that never finished. This only repairs this
        service's in-memory registry; durable recovery stays with the caller.
        """
        recovered: list[RunSnapshot] = []
        with self._lock:
            for run in self._runs.values():
                if run.snapshot.status != "running" or run.executing:
                    continue
                run.prior_errors.update({
                    item.stage: item.error
                    for item in run.snapshot.stages
                    if item.error
                })
                self._update(
                    run,
                    status="interrupted",
                    stages=self._requeue(run.snapshot.stages),
                    note="Recovered from an interrupted run; completed stages retained.",
                )
                recovered.append(run.snapshot)
        return tuple(recovered)

    def run(self, run_id: str) -> RunSnapshot:
        with self._lock:
            run = self._runs[run_id]
            if run.executing:
                raise ValueError("Run is already executing")
            status = run.snapshot.status
            resuming = status in _RETRYABLE_STATUSES
            if not resuming and status != "approved":
                raise ValueError("Run requires explicit approval and can execute only once")
            if resuming:
                run.prior_errors.update({
                    item.stage: item.error
                    for item in run.snapshot.stages
                    if item.error
                })
                self._update(
                    run,
                    status="running",
                    stages=self._requeue(run.snapshot.stages),
                    cancel_requested=False,
                    note=f"Resumed after {status}; completed stages retained.",
                )
            else:
                self._update(run, status="running", note=None)
            run.executing = True
            available = set(run.snapshot.completed_prerequisites)
            available.update(
                item.stage
                for item in run.snapshot.stages
                if item.status == "completed"
            )
            probe = self._cancel_probe(run)
        try:
            for stage in run.snapshot.selected_stages:
                with self._lock:
                    current = next(
                        item for item in run.snapshot.stages if item.stage == stage
                    )
                    if current.status == "completed":
                        # A prior attempt already returned successfully for this
                        # stage; its commits belong to the caller and must not
                        # be produced a second time by a retry.
                        available.add(stage)
                        continue
                    if run.snapshot.cancel_requested:
                        return self._finish_pending(run, "cancelled")
                    missing = tuple(
                        item for item in STAGES[: STAGES.index(stage)] if item not in available
                    )
                    if missing:
                        stages = tuple(
                            replace(item, status="blocked", blocked_by=missing)
                            if item.status == "pending"
                            else item
                            for item in run.snapshot.stages
                        )
                        return self._update(run, status="blocked", stages=stages)
                    attempt = run.attempts.get(stage, 0) + 1
                    run.attempts[stage] = attempt
                    self._update(
                        run,
                        stages=tuple(
                            replace(item, status="running", attempt=attempt)
                            if item.stage == stage
                            else item
                            for item in run.snapshot.stages
                        ),
                    )
                    snapshot = run.snapshot
                try:
                    callback = self._callbacks.get(stage)
                    if callback is None:
                        raise RuntimeError(f"No callback configured for {stage.value}")
                    callback(
                        StageContext(
                            run_id,
                            stage,
                            snapshot.actor_id,
                            snapshot.approved_by,
                            snapshot.scope,
                            snapshot.settings,
                            attempt=attempt,
                            prior_error=run.prior_errors.get(stage),
                            is_cancel_requested=probe,
                        )
                    )
                except Exception as exc:
                    # Keep every completed stage untouched. The service owns no
                    # transaction, so already committed batches survive here;
                    # a later run() resumes from the failed stage only.
                    with self._lock:
                        stages = tuple(
                            replace(
                                item,
                                status="failed",
                                error=f"{type(exc).__name__}: {exc}",
                            )
                            if item.stage == stage
                            else replace(item, status="blocked", blocked_by=(stage,))
                            if item.status == "pending"
                            else item
                            for item in run.snapshot.stages
                        )
                        return self._update(
                            run,
                            status="failed",
                            stages=stages,
                            note=(
                                "Stage failed; completed stages were retained. Fix the "
                                "cause and call run() again to resume."
                            ),
                        )
                with self._lock:
                    available.add(stage)
                    run.prior_errors.pop(stage, None)
                    self._update(
                        run,
                        stages=tuple(
                            replace(item, status="completed")
                            if item.stage == stage
                            else item
                            for item in run.snapshot.stages
                        ),
                    )
            with self._lock:
                if run.snapshot.cancel_requested:
                    self._finish_pending(run, "cancelled")
                    return run.snapshot
                return self._update(run, status="completed", note=None)
        except BaseException as exc:
            # KeyboardInterrupt, SystemExit, asyncio.CancelledError and other
            # BaseException exits must not leave a truthful-looking "running"
            # run that can never be retried.
            with self._lock:
                stages = tuple(
                    replace(item, status="pending", error=None, blocked_by=(), attempt=0)
                    if item.status == "running"
                    else item
                    for item in run.snapshot.stages
                )
                self._update(
                    run,
                    status="interrupted",
                    stages=stages,
                    note=f"Interrupted by {type(exc).__name__}: {exc}",
                )
            raise
        finally:
            with self._lock:
                run.executing = False
