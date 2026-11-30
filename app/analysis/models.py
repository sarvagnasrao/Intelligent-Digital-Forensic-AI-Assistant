"""Models for background entity extraction and relationship analysis.

Local and cloud analysis can each run once per examination. Relationships are
case-level and are rebuilt from the entities as evidence changes.
"""
from __future__ import annotations

import enum
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
    Index,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.auth.models import Case
    from app.evidence.models import Evidence
    from app.examination.models import ExaminationJob


class AnalysisJobStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class RelationshipKind(str, enum.Enum):
    # Two entities that appear in the same artifact(s).
    SHARED_ENTITY = "shared_entity"
    # Two artifacts that mention at least one of the same identifiers.
    RELATED_ARTIFACTS = "related_artifacts"
    # The same bytes found under two different paths or evidence items.
    DUPLICATE_CONTENT = "duplicate_content"


class RelationshipStatus(str, enum.Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class AnalysisJob(Base):
    """One background analysis run for one evidence item."""

    __tablename__ = "analysis_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)

    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("evidence.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # One analysis per examination: re-examining creates a new examination job,
    # which is exactly when the artifact set changed and analysis is due again.
    examination_job_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("examination_jobs.id", ondelete="CASCADE"),
        nullable=True,
        unique=True,
    )
    # Cloud work is separate so it can be queued for an already-analysed
    # examination without replacing its local job or deterministic results.
    cloud_examination_job_id: Mapped[int | None] = mapped_column(
        ForeignKey("examination_jobs.id", ondelete="CASCADE"), nullable=True
    )
    cloud_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cloud_plan_ready: Mapped[bool | None] = mapped_column(Boolean)

    status: Mapped[AnalysisJobStatus] = mapped_column(
        Enum(AnalysisJobStatus), default=AnalysisJobStatus.PENDING, nullable=False, index=True
    )
    stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    progress_percent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    progress_message: Mapped[str | None] = mapped_column(String(512), nullable=True)

    artifact_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    entity_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    relationship_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    llm_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    parameters_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    case: Mapped["Case"] = relationship("Case")
    evidence: Mapped["Evidence"] = relationship("Evidence")
    examination_job: Mapped["ExaminationJob"] = relationship(
        "ExaminationJob", foreign_keys=[examination_job_id]
    )

    __table_args__ = (
        Index("ix_analysis_case_status", "case_id", "status"),
        Index("ix_analysis_evidence", "evidence_id"),
        Index("uq_analysis_cloud_examination", "cloud_examination_job_id", unique=True),
    )

    def __repr__(self) -> str:
        return (
            f"<AnalysisJob(id={self.id}, job_id={self.job_id}, "
            f"status={self.status.value})>"
        )


class CloudAnalysisPassage(Base):
    """Durable result or skip outcome for one bounded source span."""

    __tablename__ = "cloud_analysis_passages"

    job_id: Mapped[int] = mapped_column(
        ForeignKey("analysis_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    passage_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    artifact_id: Mapped[int] = mapped_column(
        ForeignKey("artifacts.id", ondelete="CASCADE"), index=True
    )
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    source_hash: Mapped[str | None] = mapped_column(String(64))
    source_path: Mapped[str | None] = mapped_column(String(1024))
    source_incomplete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    result_json: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(String(256))
    model: Mapped[str | None] = mapped_column(String(512))

    __table_args__ = (Index("ix_cloud_passage_job_artifact", "job_id", "artifact_id", "char_start"),)


class EntityRelationship(Base):
    """A link between two entity values, with the evidence that supports it.

    Nothing is asserted without support: ``artifact_ids_json`` lists every
    artifact where both values occur, and the UI shows that list next to the
    confirm/reject buttons.
    """

    __tablename__ = "entity_relationships"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )

    kind: Mapped[RelationshipKind] = mapped_column(
        Enum(RelationshipKind), default=RelationshipKind.SHARED_ENTITY, nullable=False
    )
    left_type: Mapped[str] = mapped_column(String(32), nullable=False)
    left_value: Mapped[str] = mapped_column(String(512), nullable=False)
    right_type: Mapped[str] = mapped_column(String(32), nullable=False)
    right_value: Mapped[str] = mapped_column(String(512), nullable=False)

    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    shared_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    artifact_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[RelationshipStatus] = mapped_column(
        Enum(RelationshipStatus), default=RelationshipStatus.PENDING, nullable=False, index=True
    )
    reviewed_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    built_by_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "case_id", "kind",
            "left_type", "left_value", "right_type", "right_value",
            name="uq_relationship_case_pair",
        ),
        Index("ix_relationship_case_score", "case_id", "score"),
        Index("ix_relationship_case_status", "case_id", "status"),
    )

    def __repr__(self) -> str:
        return (
            f"<EntityRelationship({self.left_value!r} <-> {self.right_value!r}, "
            f"shared={self.shared_count})>"
        )


class AnomalyObservation(Base):
    """Explainable deterministic anomaly indicator for one artifact."""

    __tablename__ = "anomaly_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    artifact_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rule: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    source_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_anomaly_case", "case_id"),
        Index("ix_anomaly_artifact", "artifact_id"),
        Index("ix_anomaly_content_key", "content_key"),
    )


class CredentialIndicator(Base):
    """Masked credential-like indicator for one artifact."""

    __tablename__ = "credential_indicators"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    artifact_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    indicator_type: Mapped[str] = mapped_column(String(64), nullable=False)
    masked_value: Mapped[str] = mapped_column(String(256), nullable=False)
    source_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_credential_case", "case_id"),
        Index("ix_credential_artifact", "artifact_id"),
        Index("ix_credential_content_key", "content_key"),
    )


class ContradictionObservation(Base):
    __tablename__ = "contradiction_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    left_artifact_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    right_artifact_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    subject: Mapped[str | None] = mapped_column(String(256), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    left_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)
    right_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)
    review_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    candidate_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_contradiction_case", "case_id"),)


class RelationshipSupport(Base):
    """Normalized source-support references for an EntityRelationship."""

    __tablename__ = "relationship_supports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    relationship_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("entity_relationships.id", ondelete="CASCADE"), nullable=False, index=True
    )
    artifact_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    evidence_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("evidence.id", ondelete="CASCADE"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_rel_support_rel", "relationship_id"),
        Index("ix_rel_support_artifact", "artifact_id"),
        Index("ix_rel_support_evidence", "evidence_id"),
        UniqueConstraint("relationship_id", "artifact_id", name="uq_rel_support_artifact"),
        UniqueConstraint("relationship_id", "evidence_id", name="uq_rel_support_evidence"),
        # A support row carries exactly one source type: artifact XOR evidence.
        CheckConstraint(
            "(artifact_id IS NULL) != (evidence_id IS NULL)",
            name="ck_rel_support_single_source",
        ),
    )

class CloudAnalysisCache(Base):
    __tablename__ = "cloud_analysis_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(512), nullable=False)
    model: Mapped[str] = mapped_column(String(256), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    context_version: Mapped[str] = mapped_column(String(32), nullable=False)
    result_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("case_id", "input_hash", "provider", "endpoint", "model", "prompt_version", "schema_version", "context_version", name="uq_cloud_analysis_cache"),
        Index("ix_cloud_cache_case", "case_id"),
    )


class CloudSlotReservation(Base):
    """Cross-process provider request-slot reservation.

    Every outbound provider request holds exactly one reservation in this
    shared table. The worker owns the authoritative lease for evidence, chat
    and planning; direct embedding requests hold their own single lease.
    Desktop dispatch uses only a process-local semaphore and pacing, so one
    request can never consume two cross-process slots. Reservations expire
    automatically after a crash via ``expires_at``.
    """

    __tablename__ = "cloud_slot_reservations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_key: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LeadReconsideration(Base):
    """Structured history of a lead's re-evaluation after a memory correction."""

    __tablename__ = "lead_reconsiderations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    memory_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("case_memories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    finding_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("findings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)  # supported | unsupported | preserved
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_reconsideration_case", "case_id"),)


class Watchlist(Base):
    __tablename__ = "watchlists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    pattern: Mapped[str] = mapped_column(String(512), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_watchlist_case", "case_id"),)


class WatchlistMatch(Base):
    __tablename__ = "watchlist_matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    watchlist_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("watchlists.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    artifact_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    match_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_watchlist_match_case", "case_id"),
        Index("ix_watchlist_match_watchlist", "watchlist_id"),
        Index("ix_watchlist_match_key", "match_key"),
    )


class CloudDestinationConsent(Base):
    """Purpose-scoped, destination-scoped consent for one cloud disclosure path.

    Multiple rows may coexist for one case: authorizing embeddings must not
    revoke an existing chat or evidence-analysis authorization. A revoked row
    is retained as history with ``revoked_at`` set.
    """

    __tablename__ = "cloud_destination_consents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False
    )
    authorized_by_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)  # chat|evidence|embeddings|planning
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    connection_id: Mapped[str] = mapped_column(String(256), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(512), nullable=False)
    model: Mapped[str] = mapped_column(String(512), nullable=False)
    scope_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    consent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        # No uniqueness across revoked history: re-granting a destination must
        # preserve the earlier consent/revocation as audit history. The service
        # deduplicates only active rows. Names match migration 027 exactly.
        Index("ix_cloud_consent_case", "case_id"),
        Index("ix_cloud_consent_actor", "authorized_by_id"),
        Index("ix_cloud_consent_case_purpose", "case_id", "purpose"),
        Index("ix_cloud_consent_scope", "scope_hash"),
    )
