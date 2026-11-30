"""Queue and process bounded passages from locally persisted examinations."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from itertools import batched
from typing import TYPE_CHECKING

from sqlalchemy import delete, exists, func, or_, select, tuple_, update
from sqlalchemy.dialects.sqlite import insert

from app.analysis.cloud_authorization import cloud_evidence_scope
from app.analysis.cloud_client import CloudAnalysisError, snapshot_cloud_selection, submit_passage
from app.analysis.cloud_results import store_cloud_result, validate_cloud_output
from app.analysis.models import AnalysisJob, AnalysisJobStatus, CloudAnalysisPassage
from app.artifacts.models import Artifact
from app.auth.models import Case, User
from app.auth.service import AuthService
from app.config import get_config
from app.evidence.models import Evidence, EvidenceStatus
from app.examination.models import ExaminationJob, ExaminationOperation, JobStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from sqlalchemy.orm import Session

    from app.analysis.service import AnalysisService


PAGE_SIZE = 32
PASSAGE_CHARS = 4_000
MAX_ATTEMPTS = 3
RETRYABLE_OUTCOMES = ("invalid_output", "provider_error", "retry_wait")
_SKIPPED = ("unsupported", "read_error", "deleted", "no_text", "blank")
_FILE_OPERATIONS = (
    ExaminationOperation.FULL_EXAMINATION,
    ExaminationOperation.FILE_TRAVERSAL,
    ExaminationOperation.FILE_EXTRACTION,
)
_LEGACY_PLACEHOLDER = re.compile(
    r"\[(?:Image|Office Document|SQLite Database) - \d+ (?:bytes|KB|MB|GB)\]"
)


class CloudAnalysisInterrupted(Exception):
    """Cloud processing can resume from its last committed passage."""


def _active_evidence():
    return Evidence.removed_at.is_(None) & (Evidence.status != EvidenceStatus.ARCHIVED)


def active_cloud_examination():
    """Require a current examination of evidence still available to the case."""
    return exists(
        select(1)
        .select_from(ExaminationJob)
        .join(Evidence, Evidence.id == ExaminationJob.evidence_id)
        .join(Case, Case.id == ExaminationJob.case_id)
        .where(
            ExaminationJob.id == AnalysisJob.cloud_examination_job_id,
            ExaminationJob.case_id == AnalysisJob.case_id,
            ExaminationJob.evidence_id == AnalysisJob.evidence_id,
            ExaminationJob.status == JobStatus.COMPLETED,
            Evidence.case_id == Case.id,
            _active_evidence(),
            Case.archived_at.is_(None),
        )
        .correlate(AnalysisJob)
    )


def _eligible_examinations(case_id: int):
    return (
        select(ExaminationJob.id, ExaminationJob.evidence_id)
        .join(Evidence, Evidence.id == ExaminationJob.evidence_id)
        .join(Case, Case.id == ExaminationJob.case_id)
        .where(
            ExaminationJob.case_id == case_id,
            ExaminationJob.status == JobStatus.COMPLETED,
            Evidence.case_id == case_id,
            Case.archived_at.is_(None),
            Case.status != "closed",
            _active_evidence(),
            or_(
                ExaminationJob.operation.in_(_FILE_OPERATIONS),
                exists(select(1).where(Artifact.examination_job_id == ExaminationJob.id)),
            ),
        )
    )


def authorized_selection(session: Session, case_id: int, *, required: bool = False):
    """Resolve the current named destination and check its case authorization."""
    try:
        selection = snapshot_cloud_selection(get_config())
    except CloudAnalysisError:
        if required:
            raise
        return None
    if selection is None:
        if required:
            raise CloudAnalysisError("Enable cloud evidence analysis in Settings first.")
        return None
    # Migration 027 is authoritative. Only an active, exact purpose="evidence"
    # consent for this validated destination may authorize disclosure; the
    # legacy case-level flag is never an implicit grant or a fallback.
    from app.analysis.cloud_consent import authorize

    if not authorize(
        session,
        case_id,
        "evidence",
        provider=selection["provider"],
        connection_id=selection["connection_id"],
        endpoint=selection["endpoint"],
        model=selection["model"],
    ):
        if required:
            raise CloudAnalysisError(
                "This case has not authorized the current cloud evidence analysis "
                "destination. Grant purpose='evidence' consent for this exact "
                "connection, endpoint and model in Settings."
            )
        return None
    return selection


def _parameters(examination_id: int, selection: dict) -> str:
    return json.dumps({
        "mode": "cloud",
        "examination_job_id": examination_id,
        "cloud_selection": selection,
    })


def _insert_job(session: Session, case_id: int, evidence_id: int, exam_id: int, selection: dict):
    return session.execute(
        insert(AnalysisJob).values(
            job_id=f"ANL-CLOUD-{exam_id}",
            case_id=case_id,
            evidence_id=evidence_id,
            cloud_examination_job_id=exam_id,
            status=AnalysisJobStatus.PENDING,
            stage="cloud_queued",
            progress_message="Queued for cloud evidence analysis",
            parameters_json=_parameters(exam_id, selection),
        ).on_conflict_do_nothing(index_elements=[AnalysisJob.cloud_examination_job_id])
    ).rowcount


def enqueue_examination(session: Session, exam: ExaminationJob, selection: dict) -> bool:
    eligible = session.execute(
        _eligible_examinations(exam.case_id).where(ExaminationJob.id == exam.id)
    ).first()
    return bool(eligible and _insert_job(session, exam.case_id, exam.evidence_id, exam.id, selection))


def enqueue_missing(
    session: Session, case_id: int, selection: dict, *, one_page: bool,
) -> int:
    """The timer only enqueues one bounded page; an explicit request may drain it."""
    query = _eligible_examinations(case_id).where(
        ~exists(select(1).where(AnalysisJob.cloud_examination_job_id == ExaminationJob.id))
    )
    created = last = 0
    while True:
        rows = session.execute(
            query.where(ExaminationJob.id > last).order_by(ExaminationJob.id).limit(PAGE_SIZE)
        ).all()
        for exam_id, evidence_id in rows:
            created += _insert_job(session, case_id, evidence_id, exam_id, selection)
            last = exam_id
        if one_page or len(rows) < PAGE_SIZE:
            return created


def requeue_job(session: Session, job: AnalysisJob, selection: dict) -> bool:
    """Explicitly retry incomplete passages, preserving committed good results."""
    parameters = _parameters(job.cloud_examination_job_id, selection)
    if job.status == AnalysisJobStatus.PENDING and parameters == job.parameters_json:
        return False
    result = session.execute(update(AnalysisJob).where(
        AnalysisJob.id == job.id,
        AnalysisJob.status == job.status,
        AnalysisJob.status.in_((
            AnalysisJobStatus.PENDING, AnalysisJobStatus.INTERRUPTED,
            AnalysisJobStatus.FAILED, AnalysisJobStatus.CANCELLED,
        )),
        active_cloud_examination(),
    ).values(
        status=AnalysisJobStatus.PENDING,
        stage="cloud_queued",
        progress_percent=0,
        progress_message="Queued to resume cloud evidence analysis",
        error_message=None,
        started_at=None,
        completed_at=None,
        parameters_json=parameters,
    ))
    if result.rowcount:
        session.execute(update(CloudAnalysisPassage).where(
            CloudAnalysisPassage.job_id == job.id,
            CloudAnalysisPassage.status.in_(RETRYABLE_OUTCOMES),
        ).values(status="pending", attempts=0))
    return bool(result.rowcount)


def requeue_existing(session: Session, case_id: int, selection: dict) -> int:
    created = enqueue_missing(session, case_id, selection, one_page=False)
    last = 0
    while True:
        jobs = session.scalars(select(AnalysisJob).where(
            AnalysisJob.id > last,
            AnalysisJob.case_id == case_id,
            AnalysisJob.cloud_examination_job_id.is_not(None),
            AnalysisJob.status.in_((
                AnalysisJobStatus.PENDING, AnalysisJobStatus.INTERRUPTED, AnalysisJobStatus.FAILED,
            )),
            active_cloud_examination(),
        ).order_by(AnalysisJob.id).limit(PAGE_SIZE)).all()
        for job in jobs:
            created += requeue_job(session, job, selection)
            last = job.id
        if len(jobs) < PAGE_SIZE:
            return created


def _case_passages(case_id: int, *columns):
    return (
        select(*columns)
        .select_from(CloudAnalysisPassage)
        .join(AnalysisJob, AnalysisJob.id == CloudAnalysisPassage.job_id)
        .join(Artifact, Artifact.id == CloudAnalysisPassage.artifact_id)
        .where(
            AnalysisJob.case_id == case_id,
            Artifact.case_id == case_id,
            Artifact.evidence_id == AnalysisJob.evidence_id,
            Artifact.examination_job_id == AnalysisJob.cloud_examination_job_id,
            Artifact.content_hash.is_not_distinct_from(CloudAnalysisPassage.source_hash),
            Artifact.source_path.is_not_distinct_from(CloudAnalysisPassage.source_path),
            active_cloud_examination(),
        )
    )


def list_results(session: Session, case_id: int, limit: int) -> list[dict]:
    rows = session.execute(
        _case_passages(
            case_id, CloudAnalysisPassage, Artifact.artifact_id, Artifact.evidence_id,
            Artifact.source_path,
        )
        .where(CloudAnalysisPassage.status == "completed")
        .order_by(AnalysisJob.id.desc(), CloudAnalysisPassage.artifact_id,
                  CloudAnalysisPassage.char_start)
        .limit(max(1, limit))
    )
    return [
        {
            "artifact_pk": passage.artifact_id,
            "artifact_id": artifact_id,
            "evidence_id": evidence_id,
            "path": path,
            "passage_id": passage.passage_id,
            "start": passage.char_start,
            "end": passage.char_end,
            "result": json.loads(passage.result_json),
            "provider": passage.provider,
            "model": passage.model,
        }
        for passage, artifact_id, evidence_id, path in rows
    ]


def case_progress(session: Session, case_id: int) -> dict:
    passage = CloudAnalysisPassage
    counts = dict(session.execute(
        _case_passages(case_id, passage.status, func.count()).group_by(passage.status)
    ).all())
    job = session.execute(
        select(AnalysisJob.stage, AnalysisJob.progress_message, AnalysisJob.error_message)
        .where(AnalysisJob.case_id == case_id, active_cloud_examination())
        .order_by(
            (AnalysisJob.status == AnalysisJobStatus.RUNNING).desc(),
            (AnalysisJob.stage == "cloud_retry_wait").desc(),
            AnalysisJob.updated_at.desc(),
            AnalysisJob.id.desc(),
        )
        .limit(1)
    ).one_or_none()
    return {
        "eligible": sum(count for status, count in counts.items() if status not in _SKIPPED),
        "finished": counts.get("completed", 0),
        "failed": counts.get("invalid_output", 0) + counts.get("provider_error", 0),
        "no_text": sum(counts.get(status, 0) for status in _SKIPPED if status != "blank"),
        "stage": job.stage if job else None,
        "message": job.progress_message if job else None,
        "error": job.error_message if job else None,
    }


def _extraction_status(artifact: Artifact, text: str) -> tuple[str | None, bool]:
    try:
        metadata = json.loads(artifact.metadata_json or "{}")
    except (TypeError, ValueError):
        metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    if (metadata.get("deleted") or metadata.get("allocated") is False
            or artifact.description == "Deleted file"):
        return "deleted", False
    extraction_status = metadata.get("extraction_status")
    incomplete = extraction_status == "partial" or bool(metadata.get("content_truncated"))
    if extraction_status in ("error", "failed", "read_error") or (
        metadata.get("read_error") and extraction_status != "partial"
    ):
        return "read_error", incomplete
    if (extraction_status in ("unsupported", "unsupported_or_no_text")
            or _LEGACY_PLACEHOLDER.fullmatch(text)):
        return "unsupported", incomplete
    if not text or extraction_status == "no_text":
        return "no_text", incomplete
    return None, incomplete


def _passage_id(artifact: Artifact, start: int, text: str) -> str:
    parts = (artifact.case_id, artifact.artifact_id, artifact.content_hash,
             artifact.source_path, start, text)
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8"))
    return digest.hexdigest()


def _retry_at(delay: int) -> datetime:
    now = datetime.now(UTC)
    try:
        return now + timedelta(seconds=max(2, delay))
    except OverflowError:
        return datetime.max.replace(tzinfo=UTC)


class CloudAnalysisRun:
    """Run one cloud job, with one provider request in flight and no open DB write."""

    def __init__(
        self, service: AnalysisService, job: AnalysisJob, user: User,
        interrupted: Callable[[], bool],
    ):
        self.service = service
        self.session = service.session
        self.job = job
        self.claim = job.started_at
        self.user_id = user.id
        self.interrupted = interrupted
        self.selection = service._job_parameters(job).get("cloud_selection")
        self.counts: Counter[str] = Counter()
        self.eligible = 0
        self.incomplete = 0
        self.total = 0
        # Cache rows rejected by validation are deleted in the caller-owned
        # transaction, never during the read-only preparation phase.
        self._invalid_cache_ids: list[int] = []
        self._cache_row_ids: dict[str, int] = {}

    def _check_active(self) -> User:
        self.service._check_cancelled(self.job)
        if self.interrupted():
            raise CloudAnalysisInterrupted("Cloud analysis interrupted; it will resume on return.")
        case_id = self.job.case_id
        user = self.session.get(User, self.user_id, populate_existing=True)
        case = self.session.get(Case, case_id, populate_existing=True)
        if (case is None or not AuthService(self.session).user_can_write_case(user, case_id)
                or self.session.scalar(
                    select(AnalysisJob.id).where(
                        AnalysisJob.id == self.job.id,
                        AnalysisJob.started_at == self.claim,
                        active_cloud_examination(),
                    )
                ) is None):
            raise CloudAnalysisInterrupted("Cloud analysis interrupted; the source is unavailable.")
        selection = authorized_selection(self.session, case_id)
        if selection is None:
            raise CloudAnalysisInterrupted("Cloud analysis is waiting for case authorization.")
        if not isinstance(self.selection, dict) or (
            cloud_evidence_scope(selection) != cloud_evidence_scope(self.selection)
        ):
            raise CloudAnalysisError(
                "The queued cloud destination changed. Queue this evidence again for the selected model."
            )
        return user

    def _reserve_write(self) -> User:
        # Obtain SQLite's writer lock before checking state used to accept the
        # response. Concurrent cancellation, removal and edits then serialize.
        self.session.execute(update(AnalysisJob).where(
            AnalysisJob.id == self.job.id, AnalysisJob.status == AnalysisJobStatus.RUNNING,
            AnalysisJob.started_at == self.claim,
        ).values(updated_at=datetime.now(UTC)))
        return self._check_active()

    def _check_source(self, artifact: Artifact, start: int, text: str) -> None:
        source = select(Artifact.id).where(
            Artifact.id == artifact.id,
            Artifact.case_id == self.job.case_id,
            Artifact.evidence_id == self.job.evidence_id,
            Artifact.examination_job_id == self.job.cloud_examination_job_id,
            Artifact.content_hash.is_not_distinct_from(artifact.content_hash),
            Artifact.source_path.is_not_distinct_from(artifact.source_path),
            Artifact.metadata_json.is_not_distinct_from(artifact.metadata_json),
        )
        current = self.session.scalar(source.where(
            func.substr(Artifact.content_text, start + 1, len(text)) == text,
        ))
        if current is not None:
            return
        # SQLite string functions stop at embedded NULs; use Python offsets
        # when the database cannot verify the exact passage by itself.
        current_text = self.session.scalar(source.with_only_columns(Artifact.content_text))
        if current_text is None or current_text[start:start + len(text)] != text:
            raise CloudAnalysisInterrupted("Cloud analysis interrupted; the source changed.")

    def _progress_message(self) -> str:
        counts = self.counts
        no_text = sum(counts[key] for key in ("unsupported", "read_error", "deleted", "no_text"))
        return (
            f"Cloud: {counts['completed']:,}/{self.eligible:,} passages analyzed, "
            f"{counts['invalid_output']:,} "
            f"invalid responses; {no_text:,} files without usable text "
            f"({counts['unsupported']:,} unsupported, {counts['read_error']:,} read errors, "
            f"{counts['deleted']:,} deleted); {self.incomplete:,} partial or truncated; "
            f"{self.total:,} artifacts"
        )

    def _record(self, passage: CloudAnalysisPassage, status: str, result: dict | None = None):
        self.counts[passage.status] -= 1
        self.counts[status] += 1
        passage.status = status
        passage.provider = self.selection["connection_name"]
        passage.model = self.selection["model"]
        passage.result_json = json.dumps(result) if result is not None else None

    def _plan_artifact(self, artifact: Artifact):
        text = artifact.content_text or ""
        skip, incomplete = _extraction_status(artifact, text.strip())
        windows = (
            ((0, ""),) if skip else
            ((start, text[start:start + PASSAGE_CHARS]) for start in range(0, len(text), PASSAGE_CHARS))
        )
        for start, window in windows:
            yield {
                "job_id": self.job.id,
                "passage_id": _passage_id(artifact, start, window),
                "artifact_id": artifact.id,
                "char_start": start,
                "char_end": start + len(window),
                "source_hash": artifact.content_hash,
                "source_path": artifact.source_path,
                "source_incomplete": incomplete,
                "status": skip or ("pending" if window.strip() else "blank"),
            }

    def _plan(self, artifact_ids) -> None:
        last = processed = 0
        insert_passages = insert(CloudAnalysisPassage).on_conflict_do_nothing(
            index_elements=[CloudAnalysisPassage.job_id, CloudAnalysisPassage.passage_id],
        )
        while True:
            page = self.session.scalars(
                artifact_ids.where(Artifact.id > last).order_by(Artifact.id).limit(PAGE_SIZE)
            ).all()
            if not page:
                break
            for artifact_id in page:
                self._check_active()
                artifact = self.session.get(Artifact, artifact_id, populate_existing=True)
                if artifact is not None and artifact.examination_job_id == self.job.cloud_examination_job_id:
                    for batch in batched(self._plan_artifact(artifact), PAGE_SIZE):
                        self._reserve_write()
                        self.session.execute(insert_passages, list(batch))
                        self.session.commit()
                last = artifact_id
                processed += 1
            self.service._progress(
                self.job, 1 + 9 * processed // max(1, self.total), "cloud_preparing",
                f"Preparing cloud passages: {processed:,}/{self.total:,} artifacts",
            )
        self._reserve_write()
        self.job.cloud_plan_ready = True
        self.session.commit()

    async def run(self) -> dict:
        self._check_active()
        artifact_ids = select(Artifact.id).where(
            Artifact.case_id == self.job.case_id,
            Artifact.evidence_id == self.job.evidence_id,
            Artifact.examination_job_id == self.job.cloud_examination_job_id,
        )
        self.total = self.session.scalar(select(func.count()).select_from(artifact_ids.subquery()))
        self.job.artifact_count = self.total
        if not self.job.cloud_plan_ready:
            self.service._progress(
                self.job, 1, "cloud_preparing", "Preparing cloud evidence passages",
            )
            self._plan(artifact_ids)
        passage = CloudAnalysisPassage
        rows = _case_passages(self.job.case_id, passage).where(passage.job_id == self.job.id)
        self.counts = Counter(dict(self.session.execute(
            rows.with_only_columns(passage.status, func.count()).group_by(passage.status)
        ).all()))
        self.eligible = sum(
            count for status, count in self.counts.items() if status not in _SKIPPED
        )
        self.incomplete = self.session.scalar(rows.with_only_columns(
            func.count(passage.artifact_id.distinct())
        ).where(passage.source_incomplete.is_(True)))
        self._persist_progress()

        next_page = rows.where(passage.status.in_(("pending", "retry_wait"))).order_by(
            passage.artifact_id, passage.char_start, passage.passage_id,
        ).limit(PAGE_SIZE)
        position = tuple_(passage.artifact_id, passage.char_start, passage.passage_id)
        last = (0, -1, "")
        artifact = None
        # Two-phase batch processing: concurrent HTTP transport, sequential persistence.
        # SQLAlchemy session state is never shared across concurrent tasks.
        while True:
            page = self.session.scalars(next_page.where(position > last)).all()
            if not page:
                break
            batch = list(page)
            for pending in batch:
                last = (pending.artifact_id, pending.char_start, pending.passage_id)

            # Phase 1 - preparation and cache lookup on the single session.
            prepared = []
            misses = []
            for pending in batch:
                art = self.session.get(Artifact, pending.artifact_id, populate_existing=True)
                if art is None:
                    raise CloudAnalysisInterrupted("Cloud analysis interrupted; the source changed.")
                text = (art.content_text or "")[pending.char_start:pending.char_end]
                cached = self._cache_lookup(text, pending.passage_id)
                if cached is not None:
                    prepared.append((art, pending, None, cached))
                else:
                    prepared.append((art, pending, None, None))
                    misses.append((art, pending, text, pending.passage_id))

            # Phase 2 - concurrent provider requests (no session access).
            raw_by_id = await self._submit_concurrent(misses) if misses else {}

            # Phase 3 - sequential validation and persistence on the single session.
            for art, pending, _, cached in prepared:
                if self.interrupted():
                    raise CloudAnalysisInterrupted("Cloud analysis interrupted; it will resume on return.")
                raw = raw_by_id.get(pending.passage_id)
                outcome = await self._process(
                    art, pending,
                    raw_override=raw if cached is None else None,
                    cached_override=cached,
                )
                if outcome is not None:
                    return outcome

        self._reserve_write()
        message = self._progress_message()
        stage = "cloud_done" if self.counts["completed"] else "cloud_no_text"
        status = AnalysisJobStatus.COMPLETED
        error = None
        if self.counts["invalid_output"] or self.counts["provider_error"]:
            stage = "cloud_partial"
            status = AnalysisJobStatus.FAILED
            error = "Some cloud passages returned invalid annotations. Retry to process those passages."
        elif not self.counts["completed"]:
            prefix = "No eligible artifacts." if not self.total else "No usable extracted text."
            message = f"{prefix} {message}"
        return self._finish(status, stage, message, error=error)

    def _provider_key(self) -> str:
        """Per-connection key shared with the worker's authoritative lease."""
        return f"cloud:{self.selection.get('connection_id', 'default')}"

    async def _dispatch(
        self, text: str, passage_id: str, case_id: int, selection: dict,
    ) -> str:
        """One paced, locally bounded desktop request.

        The desktop does NOT reserve a cross-process slot here. The worker's
        ``with_lease()`` is the single authoritative reservation for every
        provider request; ``submit_passage`` applies only the local
        ``cloud_scheduler.get_semaphore()``. Pacing is per connection so an
        interruption can cancel the in-task request without abandoning a lease.
        """
        from app.analysis.cloud_scheduler import pace_request

        await pace_request(self._provider_key())
        return await submit_passage(
            get_config(), case_id=case_id, selection=selection,
            passage_id=passage_id, text=text,
        )

    def _cleanup_invalid_cache(self) -> None:
        """Delete cache rows rejected by validation in the caller's transaction."""
        if not self._invalid_cache_ids:
            return
        from app.analysis.models import CloudAnalysisCache

        self.session.execute(
            delete(CloudAnalysisCache).where(
                CloudAnalysisCache.id.in_(self._invalid_cache_ids)
            )
        )
        self._invalid_cache_ids.clear()

    async def _submit_concurrent(self, items: list[tuple[Artifact, CloudAnalysisPassage, str, str]]) -> dict[str, str | CloudAnalysisError]:
        """Dispatch provider HTTP requests concurrently under local limits.

        No SQLAlchemy session is touched here; case_id and selection are read as
        plain values so no shared session-bound attribute is accessed from a
        concurrent coroutine. The only cross-process reservation is created by
        the worker; an interruption cancels these tasks in place rather than
        merely preventing new ones. Results are keyed by passage_id and
        persisted later by ``_process`` on the run's single session.
        """
        import asyncio

        case_id = self.job.case_id
        selection = self.selection

        async def one(text: str, passage_id: str):
            try:
                result = await self._dispatch(text, passage_id, case_id, selection)
            except CloudAnalysisError as exc:
                result = exc
            return passage_id, result

        tasks = [asyncio.create_task(one(text, pid)) for _, _, text, pid in items]

        async def cancel_when_interrupted() -> None:
            # Cancellation must stop in-flight HTTP requests, not just prevent
            # new ones. The worker releases its authoritative lease in its own
            # finally block when the cancelled request unwinds.
            while any(not task.done() for task in tasks):
                if self.interrupted():
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    return
                await asyncio.sleep(0.25)

        watcher = asyncio.create_task(cancel_when_interrupted())
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            watcher.cancel()

        outcomes: dict[str, str | CloudAnalysisError] = {}
        for (_, _, _, passage_id), result in zip(items, results):
            if isinstance(result, BaseException):
                if isinstance(result, asyncio.CancelledError):
                    continue
                outcomes[passage_id] = CloudAnalysisError(
                    f"Cloud passage failed before completion: {type(result).__name__}"
                )
            else:
                outcomes[passage_id] = result
        return outcomes

    def _cache_lookup(self, text: str, passage_id: str):
        """Return a validated cached result for this passage, or None.

        A row that cannot be parsed or no longer matches the current schema
        and source is a miss. It is queued for deletion in the caller-owned
        write transaction and never silently reused.
        """
        import hashlib
        import json

        from app.analysis.models import CloudAnalysisCache
        input_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        provider_name = self.selection.get("connection_name", "cloud")
        endpoint = self.selection.get("endpoint", "")
        model = self.selection.get("model", "")
        context_parts = [str(self.job.case_id), provider_name, endpoint, model]
        context_version = hashlib.sha256("|".join(context_parts).encode()).hexdigest()[:12]
        cached = self.session.scalar(
            select(CloudAnalysisCache).where(
                CloudAnalysisCache.case_id == self.job.case_id,
                CloudAnalysisCache.input_hash == input_hash,
                CloudAnalysisCache.provider == provider_name,
                CloudAnalysisCache.endpoint == endpoint,
                CloudAnalysisCache.model == model,
                CloudAnalysisCache.prompt_version == "cloud-passage-v1",
                CloudAnalysisCache.schema_version == "cloud-output-v1",
                CloudAnalysisCache.context_version == context_version,
            )
        )
        if cached is None:
            return None
        try:
            decoded = json.loads(cached.result_json)
            if not isinstance(decoded, dict):
                raise ValueError("cached cloud result is not an object")
            # The cache is keyed by passage text, so the same answer can serve a
            # different passage id. Re-bind the echo before full validation;
            # every other field is still checked against the current source.
            decoded["passage_id"] = passage_id
            result = validate_cloud_output(passage_id, text, json.dumps(decoded))
            self._cache_row_ids[passage_id] = cached.id
            return result
        except (TypeError, ValueError):
            # Corrupt or schema-stale cache rows must not break the run or be
            # reused. Cleanup is deferred so no write lock is held during the
            # concurrent provider phase.
            self._invalid_cache_ids.append(cached.id)
            return None

    async def _process(self, artifact: Artifact, passage: CloudAnalysisPassage, raw_override=None, cached_override=None) -> dict | None:
        self._check_active()
        start = passage.char_start
        text = (artifact.content_text or "")[start:passage.char_end]
        passage_id = passage.passage_id
        if _passage_id(artifact, start, text) != passage_id:
            raise CloudAnalysisError("The saved passage no longer matches its extracted source.")

        # Release the read transaction before the slow request. The worker
        # independently verifies the named destination and current case consent.
        self._check_source(artifact, start, text)
        self.session.commit()
        # Drop rejected cache rows in the caller-owned transaction before any
        # provider work in this phase. Pacing and the local semaphore are
        # applied by _dispatch; retry/backoff handles 429/503 responses.
        self._cleanup_invalid_cache()
        if self.interrupted():
            raise CloudAnalysisInterrupted("Cloud analysis interrupted; it will resume on return.")

        import hashlib
        import json
        input_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        PROMPT_VERSION = "cloud-passage-v1"
        SCHEMA_VERSION = "cloud-output-v1"
        provider_name = self.selection.get("connection_name", "cloud")
        endpoint = self.selection.get("endpoint", "")
        model = self.selection.get("model", "")
        context_parts = [str(self.job.case_id), provider_name, endpoint, model]
        CONTEXT_VERSION = hashlib.sha256("|".join(context_parts).encode()).hexdigest()[:12]

        # Cache lookup before any provider request. Corrupt cache entries are
        # logged and treated as a miss; they are never silently reused.
        cached_result = cached_override if cached_override is not None else self._cache_lookup(text, passage_id)
        if cached_result is not None:
            user = self._reserve_write()
            self._check_source(artifact, start, text)
            try:
                with self.session.begin_nested():
                    store_cloud_result(self.session, user, self.job, artifact, passage_id, start, cached_result)
                    self.session.flush()
            except ValueError:
                # Cached result no longer validates against current source:
                # treat as invalid and fall through to a fresh provider call.
                import logging
                logging.getLogger(__name__).warning(
                    "Cached cloud result failed source validation for passage %s; retrying provider",
                    passage_id,
                )
                # Do not keep a cache row that can no longer be stored against
                # its source; remove it in this caller-owned transaction.
                row_id = self._cache_row_ids.pop(passage_id, None)
                if row_id is not None:
                    self._invalid_cache_ids.append(row_id)
                self._cleanup_invalid_cache()
                self._record(passage, "invalid_output")
                cached_result = None
            else:
                self._cache_row_ids.pop(passage_id, None)
                self._record(passage, "completed", cached_result)
                self._persist_progress()
                return None

        if raw_override is not None:
            if isinstance(raw_override, CloudAnalysisError):
                self._reserve_write()
                self._check_source(artifact, start, text)
                return self._provider_failure(passage, raw_override)
            raw = raw_override
        else:
            try:
                raw = await self._dispatch(text, passage_id, self.job.case_id, self.selection)
            except CloudAnalysisError as exc:
                self._reserve_write()
                self._check_source(artifact, start, text)
                return self._provider_failure(passage, exc)

        user = self._reserve_write()
        self._check_source(artifact, start, text)
        try:
            result = validate_cloud_output(passage_id, text, raw)
            with self.session.begin_nested():
                store_cloud_result(self.session, user, self.job, artifact, passage_id, start, result)
                self.session.flush()
            # Persist successful result to cache. A duplicate key is benign;
            # any other database failure propagates so the caller can roll the
            # transaction back instead of continuing with a poisoned session.
            from sqlalchemy.exc import IntegrityError

            from app.analysis.models import CloudAnalysisCache
            try:
                with self.session.begin_nested():
                    self.session.add(CloudAnalysisCache(
                        case_id=self.job.case_id,
                        input_hash=input_hash,
                        provider=provider_name,
                        endpoint=endpoint,
                        model=model,
                        prompt_version=PROMPT_VERSION,
                        schema_version=SCHEMA_VERSION,
                        context_version=CONTEXT_VERSION,
                        result_json=json.dumps(result),
                    ))
                    self.session.flush()
            except IntegrityError:
                pass
        except ValueError:
            self._record(passage, "invalid_output")
        else:
            self._record(passage, "completed", result)
        self._persist_progress()
        return None

    def _persist_progress(self) -> None:
        counts = self.counts
        processed = counts["completed"] + counts["invalid_output"] + counts["provider_error"]
        self.job.llm_count = counts["completed"]
        self.service._progress(
            self.job, 10 + 89 * processed // max(1, self.eligible),
            "cloud_running", self._progress_message(),
        )

    def _provider_failure(
        self, passage: CloudAnalysisPassage, exc: CloudAnalysisError,
    ) -> dict:
        passage.attempts += 1
        from app.analysis.cloud_scheduler import backoff_delay
        delay = backoff_delay(passage.attempts, exc.retry_after_seconds)
        config = get_config()
        try:
            max_attempts = max(1, min(int(getattr(config.analysis, "cloud_max_retries", 3) or 3), 10))
        except (TypeError, ValueError):
            max_attempts = MAX_ATTEMPTS
        self.job.cloud_retry_at = _retry_at(delay)
        if passage.attempts < max_attempts:
            self._record(passage, "retry_wait")
            return self._finish(
                AnalysisJobStatus.PENDING, "cloud_retry_wait",
                f"Cloud provider retry scheduled in {delay}s. " + self._progress_message(),
            )
        self._record(passage, "provider_error")
        return self._finish(
            AnalysisJobStatus.FAILED, "cloud_failed", f"{exc} {self._progress_message()}",
            error=str(exc),
        )

    def _finish(
        self, status: AnalysisJobStatus, stage: str, message: str, *, error: str | None = None,
    ) -> dict:
        self.job.status = status
        self.job.stage = stage
        self.job.progress_message = message
        self.job.error_message = error
        self.job.llm_count = self.counts["completed"]
        if status is not AnalysisJobStatus.PENDING:
            self.job.completed_at = datetime.now(UTC)
        if status is AnalysisJobStatus.COMPLETED:
            self.job.progress_percent = 100
            self.job.cloud_retry_at = None
        self.session.commit()
        return {
            "ok": status is not AnalysisJobStatus.FAILED,
            "message": message,
            "error": error,
            "waiting": status is AnalysisJobStatus.PENDING,
        }
