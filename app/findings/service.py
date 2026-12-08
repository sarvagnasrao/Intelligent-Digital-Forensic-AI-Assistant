"""Findings service for investigation findings workflow."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app.artifacts.models import Artifact
from app.artifacts.service import make_snippet
from app.auth.models import User
from app.devices.models import DeviceEvidenceLink, PhysicalDevice
from app.evidence.service import EvidenceService, HashState
from app.examination.models import ExaminationJob
from app.findings.models import Finding, FindingArtifactLink, FindingOrigin, FindingStatus
from app.util.time import format_local_date


@dataclass(frozen=True)
class ProofFile:
    db_id: int
    artifact_id: str
    label: str
    snippet: str
    sha256: str | None
    time: datetime | None
    relevance: str
    time_field: str = "modified"  # which of the file's times ``time`` is


@dataclass(frozen=True)
class ProofGroup:
    examination: str | None
    evidence: str | None
    hash_state: HashState | None
    files: list[ProofFile] = field(default_factory=list)


def _own_evidence(artifact):
    """The artifact's evidence record, or None when it cannot be relied on."""
    evidence = getattr(artifact, "evidence", None)
    if evidence is None or getattr(evidence, "case_id", None) != getattr(artifact, "case_id", None):
        return None
    return evidence


def source_provenance(artifact) -> str | None:
    """Describe a file's evidence item without exposing database IDs."""
    evidence = _own_evidence(artifact)
    if evidence is None:
        return None
    provenance = f"Evidence {evidence.evidence_id} — {evidence.name}"
    if evidence.removed_at is not None:
        provenance += " (removed from case)"
    session = object_session(evidence)
    if session is not None:
        devices = session.scalars(
            select(PhysicalDevice.label)
            .join(DeviceEvidenceLink, DeviceEvidenceLink.device_id == PhysicalDevice.id)
            .where(DeviceEvidenceLink.evidence_id == evidence.id,
                   PhysicalDevice.case_id == artifact.case_id)
            .order_by(PhysicalDevice.id)
        ).all()
        provenance += (" | Investigator-associated device(s): " + ", ".join(devices)
                       if devices else " | No associated physical device")
    return provenance


class FindingService:
    """Service for managing findings and verification workflow."""

    def __init__(self, session: Session):
        self.session = session

    def _require_writer(self, actor: User | None, case_id: int) -> None:
        from app.auth.service import AuthService

        user = self.session.get(User, actor.id) if actor is not None and actor.id is not None else None
        if user is None or not user.is_active or not AuthService(self.session).user_can_write_case(user, case_id):
            raise PermissionError("An active user with write access to the case is required")

    def _require_support(self, finding_id: int) -> None:
        """A verified finding must rest on evidence that is still in the case."""
        from app.evidence.models import Evidence

        supported = self.session.execute(
            select(FindingArtifactLink.finding_id)
            .join(Artifact, FindingArtifactLink.artifact_id == Artifact.id)
            .join(Evidence, Artifact.evidence_id == Evidence.id)
            .where(
                FindingArtifactLink.finding_id == finding_id,
                FindingArtifactLink.relevance == "supports",
                Evidence.removed_at.is_(None),
            )
            .limit(1)
        ).first()
        if supported is None:
            raise ValueError(
                "Link at least one supporting artifact from active evidence "
                "before verifying this finding."
            )

    def _generate_finding_id(self, case_id: int) -> str:
        """Generate next finding ID for case (F001, F002, ...)."""
        stmt = select(Finding).where(Finding.case_id == case_id).order_by(Finding.id.desc())
        last = self.session.execute(stmt).scalars().first()
        if last and last.finding_id.startswith("F"):
            try:
                num = int(last.finding_id[1:])
                return f"F{num + 1:03d}"
            except ValueError:
                pass
        return "F001"

    def create_finding(
        self,
        case_id: int,
        title: str,
        description: str,
        created_by: User,
        conclusion: str | None = None,
        origin: FindingOrigin = FindingOrigin.INVESTIGATOR,
        ai_question: str | None = None,
        ai_answer: str | None = None,
        ai_citations: list[dict] | None = None,
        ai_model: str | None = None,
        ai_confidence: float | None = None,
    ) -> Finding:
        """Create a new finding."""
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(created_by, case_id):
            raise PermissionError("Read-only users cannot create findings")
        finding = Finding(
            finding_id=self._generate_finding_id(case_id),
            case_id=case_id,
            title=title,
            description=description,
            conclusion=conclusion,
            status=FindingStatus.DRAFT,
            origin=origin,
            ai_question=ai_question,
            ai_answer=ai_answer,
            ai_citations_json=ai_citations and __import__("json").dumps(ai_citations),
            ai_model=ai_model,
            ai_confidence=ai_confidence,
            created_by_id=created_by.id,
        )
        self.session.add(finding)
        self.session.flush()
        return finding

    def get_finding(self, finding_id: int) -> Finding | None:
        return self.session.get(Finding, finding_id)

    def get_finding_by_finding_id(self, case_id: int, finding_id: str) -> Finding | None:
        stmt = select(Finding).where(Finding.case_id == case_id, Finding.finding_id == finding_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def list_findings(
        self,
        case_id: int,
        status: FindingStatus | None = None,
        origin: FindingOrigin | None = None,
    ) -> list[Finding]:
        stmt = select(Finding).where(Finding.case_id == case_id)
        if status:
            stmt = stmt.where(Finding.status == status)
        if origin:
            stmt = stmt.where(Finding.origin == origin)
        return list(self.session.execute(stmt.order_by(Finding.created_at.desc())).scalars().all())

    def update_finding(
        self,
        finding_id: int,
        title: str | None = None,
        description: str | None = None,
        conclusion: str | None = None,
        status: FindingStatus | None = None,
        updated_by: User | None = None,
    ) -> Finding | None:
        finding = self.get_finding(finding_id)
        if not finding:
            return None
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(updated_by, finding.case_id):
            raise PermissionError("Read-only users cannot update findings")
        from app.findings.identity import is_identity_hypothesis, validate_identity_hypothesis

        if is_identity_hypothesis(finding):
            if status in (FindingStatus.VERIFIED, FindingStatus.REJECTED):
                raise ValueError(
                    "Use the review operations to verify or reject an identity hypothesis."
                )
            validate_identity_hypothesis(self.session, finding, description)
        if status == FindingStatus.VERIFIED:
            self._require_support(finding.id)
        changed = (
            (title is not None and title != finding.title)
            or (description is not None and description != finding.description)
            or (conclusion is not None and conclusion != finding.conclusion)
        )
        if changed and finding.status in (FindingStatus.VERIFIED, FindingStatus.REJECTED):
            finding.status = FindingStatus.DRAFT
            finding.verified_by = None
            finding.verified_at = None
            finding.verification_notes = None
        if changed and status == FindingStatus.VERIFIED:
            raise ValueError("Edit and verification must be separate operations.")
        if title is not None:
            finding.title = title
        if description is not None:
            finding.description = description
        if conclusion is not None:
            finding.conclusion = conclusion
        if status is not None:
            finding.status = status
            if status == FindingStatus.VERIFIED:
                finding.verified_at = datetime.now(UTC)
            elif status in (FindingStatus.DRAFT, FindingStatus.UNDER_REVIEW):
                finding.verified_by = None
                finding.verified_by_id = None
                finding.verified_at = None
                finding.verification_notes = None
        self.session.flush()
        return finding

    def verify_finding(
        self, finding_id: int, verified_by: User, notes: str | None = None
    ) -> Finding | None:
        """Mark finding as verified."""
        finding = self.get_finding(finding_id)
        if not finding:
            return None
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(verified_by, finding.case_id):
            raise PermissionError("Read-only users cannot verify findings")
        from app.findings.identity import is_identity_hypothesis, validate_identity_hypothesis

        if is_identity_hypothesis(finding):
            validate_identity_hypothesis(self.session, finding)
        self._require_support(finding.id)
        finding.status = FindingStatus.VERIFIED
        finding.verified_by = verified_by
        finding.verified_at = datetime.now(UTC)
        finding.verification_notes = notes
        self.session.flush()
        return finding

    def reject_finding(
        self, finding_id: int, verified_by: User, notes: str | None = None
    ) -> Finding | None:
        """Reject a finding."""
        finding = self.get_finding(finding_id)
        if not finding:
            return None
        self._require_writer(verified_by, finding.case_id)
        from app.findings.identity import is_identity_hypothesis, validate_identity_hypothesis

        if is_identity_hypothesis(finding):
            validate_identity_hypothesis(self.session, finding)
        finding.status = FindingStatus.REJECTED
        finding.verified_by = verified_by
        finding.verified_at = datetime.now(UTC)
        finding.verification_notes = notes
        self.session.flush()
        return finding

    def draft_targets(self, case_id: int) -> list[Finding]:
        """Findings that files can still be added to."""
        from app.findings.identity import is_identity_hypothesis

        return [
            finding for finding in self.list_findings(case_id, status=FindingStatus.DRAFT)
            if not is_identity_hypothesis(finding)
        ]

    def source_artifact_ids(self, case_id: int) -> set[int]:
        """Files linked to any finding of the case."""
        stmt = (
            select(FindingArtifactLink.artifact_id)
            .join(Finding, FindingArtifactLink.finding_id == Finding.id)
            .where(Finding.case_id == case_id)
        )
        return set(self.session.scalars(stmt))

    def add_sources(
        self, finding_id: int, artifact_ids: list[int], relevance: str, actor: User
    ) -> int:
        """Link several files to a finding, all or none; returns how many were new.

        Does not commit.
        """
        from app.audit.service import AuditService
        from app.evidence.models import Evidence
        from app.findings.identity import is_identity_hypothesis

        finding = self.get_finding(finding_id)
        if finding is None:
            raise ValueError("That finding no longer exists.")
        self._require_writer(actor, finding.case_id)
        if is_identity_hypothesis(finding):
            raise ValueError(
                "Identity sources cannot be changed here; create a new hypothesis "
                "with the revised sources."
            )
        if relevance not in ("supports", "contradicts", "contextual"):
            raise ValueError(f"Unknown relevance: {relevance}")
        wanted = list(dict.fromkeys(artifact_ids))
        found: dict[int, Artifact] = {}
        for start in range(0, len(wanted), 500):  # SQLite limits values per query
            for artifact in self.session.scalars(
                select(Artifact)
                .join(Evidence, Artifact.evidence_id == Evidence.id)
                .where(
                    Artifact.id.in_(wanted[start:start + 500]),
                    Artifact.case_id == finding.case_id,
                    Evidence.removed_at.is_(None),
                )
            ):
                found[artifact.id] = artifact
        if len(found) != len(wanted):
            raise ValueError(
                "Artifact must belong to active evidence in the same case as the finding."
            )
        linked = {item.id for item in self.get_finding_artifacts(finding.id)}
        new = [found[key] for key in wanted if key not in linked]
        for artifact in new:
            self.link_artifact(finding.id, artifact.id, relevance, actor=actor)
            AuditService(self.session).log_event(
                event_type="finding", action="link_artifact", result="success", user=actor,
                case_id=finding.case_id, target_type="finding", target_id=finding.id,
                details={
                    "finding_id": finding.finding_id,
                    "artifact_id": artifact.artifact_id,
                    "relevance": relevance,
                },
            )
        if new:
            self.invalidate_review(finding)
            self.session.flush()
        return len(new)

    @staticmethod
    def invalidate_review(finding: Finding) -> None:
        """A changed finding has to be reviewed again."""
        if finding.status in (FindingStatus.VERIFIED, FindingStatus.REJECTED):
            finding.status = FindingStatus.DRAFT
            finding.verified_at = None
            finding.verified_by = None
            finding.verification_notes = None

    def link_artifact(
        self,
        finding_id: int,
        artifact_id: int,
        relevance: str = "supports",
        notes: str | None = None,
        cited_in_ai: bool = False,
        *,
        actor: User | None = None,
        _identity_creation: bool = False,
    ) -> FindingArtifactLink:
        """Link an artifact to a finding."""
        from app.evidence.models import Evidence

        finding = self.get_finding(finding_id)
        if finding is not None:
            self._require_writer(actor, finding.case_id)
        from app.findings.identity import is_identity_hypothesis

        if finding is not None and is_identity_hypothesis(finding) and not _identity_creation:
            raise ValueError(
                "Identity sources cannot be changed here; create a new hypothesis "
                "with the revised sources."
            )
        artifact = self.session.execute(
            select(Artifact)
            .join(Evidence, Artifact.evidence_id == Evidence.id)
            .where(
                Artifact.id == artifact_id,
                Evidence.removed_at.is_(None),
            )
        ).scalar_one_or_none()
        if finding is None or artifact is None or artifact.case_id != finding.case_id:
            raise ValueError(
                "Artifact must belong to active evidence in the same case as the finding."
            )
        link = FindingArtifactLink(
            finding_id=finding_id,
            artifact_id=artifact_id,
            relevance=relevance,
            notes=notes,
            cited_in_ai=cited_in_ai,
        )
        self.session.add(link)
        self.session.flush()
        return link

    def unlink_artifact(self, finding_id: int, artifact_id: int, *, actor: User | None = None) -> bool:
        """Remove artifact link from finding."""
        from app.findings.identity import is_identity_hypothesis

        finding = self.get_finding(finding_id)
        if finding is not None:
            self._require_writer(actor, finding.case_id)
        if finding is not None and is_identity_hypothesis(finding):
            raise ValueError(
                "Identity sources cannot be changed here; create a new hypothesis "
                "with the revised sources."
            )
        stmt = select(FindingArtifactLink).where(
            FindingArtifactLink.finding_id == finding_id,
            FindingArtifactLink.artifact_id == artifact_id,
        )
        link = self.session.execute(stmt).scalar_one_or_none()
        if link:
            self.session.delete(link)
            self.session.flush()
            return True
        return False

    def proof_chain(self, finding_id: int) -> list[ProofGroup]:
        """A finding's files, grouped by the examination and evidence they came from."""
        rows = self.session.execute(
            select(Artifact, FindingArtifactLink.relevance)
            .join(FindingArtifactLink, FindingArtifactLink.artifact_id == Artifact.id)
            .where(FindingArtifactLink.finding_id == finding_id)
            .order_by(Artifact.examination_job_id, Artifact.evidence_id, Artifact.id)
        ).all()
        evidence_service = EvidenceService(self.session)
        states: dict[int, HashState] = {}  # checking a stored copy reads the disk
        groups: dict[tuple, ProofGroup] = {}
        for artifact, relevance in rows:
            key = (artifact.examination_job_id, artifact.evidence_id)
            if key not in groups:
                evidence = _own_evidence(artifact)
                if evidence is not None and evidence.id not in states:
                    states[evidence.id] = evidence_service.hash_state(evidence)
                groups[key] = ProofGroup(
                    examination=self._examination_line(artifact),
                    evidence=source_provenance(artifact),
                    hash_state=None if evidence is None else states[evidence.id],
                )
            when = artifact.modified_time or artifact.created_time
            groups[key].files.append(ProofFile(
                db_id=artifact.id,
                artifact_id=artifact.artifact_id,
                label=artifact.name,
                snippet=make_snippet(artifact.content_text, [], width=120),
                sha256=artifact.content_hash,
                time=when,
                relevance=relevance,
                time_field="modified" if artifact.modified_time else "created",
            ))
        return list(groups.values())

    def _examination_line(self, artifact: Artifact) -> str | None:
        job = (self.session.get(ExaminationJob, artifact.examination_job_id)
               if artifact.examination_job_id else None)
        if job is None or job.case_id != artifact.case_id:
            return None
        line = f"Examination {job.job_id}, {job.status.value}"
        if job.completed_at:
            line += f" {format_local_date(job.completed_at, '%d %b %Y %H:%M')}"
        return line

    def get_finding_artifacts(self, finding_id: int) -> list[Artifact]:
        """Get all artifacts linked to a finding."""
        stmt = (
            select(Artifact)
            .join(FindingArtifactLink)
            .where(FindingArtifactLink.finding_id == finding_id)
        )
        return list(self.session.execute(stmt).scalars().all())

    def delete_finding(self, finding_id: int, deleted_by: User) -> bool:
        finding = self.get_finding(finding_id)
        if not finding:
            return False
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(deleted_by, finding.case_id):
            raise PermissionError("Read-only users cannot delete findings")
        self.session.delete(finding)
        self.session.flush()
        return True

    def get_finding_stats(self, case_id: int) -> dict:
        """Get finding statistics for a case."""
        findings = self.list_findings(case_id)
        return {
            "total": len(findings),
            "draft": sum(1 for f in findings if f.status == FindingStatus.DRAFT),
            "under_review": sum(1 for f in findings if f.status == FindingStatus.UNDER_REVIEW),
            "verified": sum(1 for f in findings if f.status == FindingStatus.VERIFIED),
            "rejected": sum(1 for f in findings if f.status == FindingStatus.REJECTED),
            "ai_suggested": sum(1 for f in findings if f.origin == FindingOrigin.AI_SUGGESTED),
            "investigator": sum(1 for f in findings if f.origin == FindingOrigin.INVESTIGATOR),
        }
