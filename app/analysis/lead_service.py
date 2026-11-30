"""Unify analytical observations into reviewable investigative leads."""
from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.models import (
    AnomalyObservation,
    ContradictionObservation,
    CredentialIndicator,
    WatchlistMatch,
)
from app.auth.models import Case
from app.findings.models import Finding, FindingOrigin, FindingStatus
from app.findings.service import FindingService


class LeadService:
    def __init__(self, session: Session):
        self.session = session

    def sync(self, case_id: int, created_by_id: int | None = None) -> int:
        created = 0
        case = self.session.get(Case, case_id)
        author_id = created_by_id or (case.created_by_id if case is not None else None)
        if author_id is None:
            return 0
        finding_service = FindingService(self.session)
        # Anomalies - dedup by source observation identity
        for obs in self.session.execute(
            select(AnomalyObservation).where(AnomalyObservation.case_id == case_id)
        ).scalars().all():
            # Content-based identity: observations are recreated each scan, so
            # their primary key cannot be used as a stable lead identity.
            source_key = f"anomaly:{obs.rule}:{obs.artifact_id}:{obs.source_ref}"
            existing = self.session.scalar(
                select(Finding).where(Finding.case_id == case_id, Finding.ai_question == source_key)
            )
            if existing is not None:
                continue
            title = f"Anomaly lead: {obs.rule}"
            finding = Finding(
                case_id=case_id,
                title=title,
                description=f"{obs.description}\nSource: {obs.source_ref}",
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                finding_id=finding_service._generate_finding_id(case_id),
                created_by_id=author_id,
                ai_question=source_key,
            )
            self.session.add(finding)
            # Link to artifact if available
            if obs.artifact_id is not None:
                from app.findings.models import FindingArtifactLink
                self.session.flush()
                link = FindingArtifactLink(finding_id=finding.id, artifact_id=obs.artifact_id)
                self.session.add(link)
            created += 1
        # Contradictions - dedup by source observation
        for obs in self.session.execute(
            select(ContradictionObservation).where(ContradictionObservation.case_id == case_id)
        ).scalars().all():
            source_key = (
                f"contradiction:{getattr(obs, 'candidate_key', None) or ''}:"
                f"{obs.left_ref}:{obs.right_ref}"
            )
            existing = self.session.scalar(
                select(Finding).where(Finding.case_id == case_id, Finding.ai_question == source_key)
            )
            if existing is not None:
                continue
            title = f"Contradiction lead: {obs.subject or 'candidate'}"
            finding = Finding(
                case_id=case_id,
                title=title,
                description=f"{obs.description}\nLeft: {obs.left_ref}\nRight: {obs.right_ref}",
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                finding_id=finding_service._generate_finding_id(case_id),
                created_by_id=author_id,
                ai_question=source_key,
            )
            self.session.add(finding)
            if obs.left_artifact_id is not None:
                from app.findings.models import FindingArtifactLink
                self.session.flush()
                link = FindingArtifactLink(finding_id=finding.id, artifact_id=obs.left_artifact_id)
                self.session.add(link)
            created += 1
        # Watchlist matches - dedup by watchlist + artifact
        for match in self.session.execute(
            select(WatchlistMatch).where(WatchlistMatch.case_id == case_id)
        ).scalars().all():
            excerpt_hash = hashlib.sha256((match.excerpt or "").encode("utf-8")).hexdigest()[:12]
            source_key = f"watchlist:{match.watchlist_id}:{match.artifact_id}:{excerpt_hash}"
            existing = self.session.scalar(
                select(Finding).where(Finding.case_id == case_id, Finding.ai_question == source_key)
            )
            if existing is not None:
                continue
            title = "Watchlist lead: keyword match"
            finding = Finding(
                case_id=case_id,
                title=title,
                description=f"Watchlist match in artifact {match.artifact_id}: {match.excerpt}",
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                finding_id=finding_service._generate_finding_id(case_id),
                created_by_id=author_id,
                ai_question=source_key,
            )
            self.session.add(finding)
            if match.artifact_id is not None:
                from app.findings.models import FindingArtifactLink
                self.session.flush()
                link = FindingArtifactLink(finding_id=finding.id, artifact_id=match.artifact_id)
                self.session.add(link)
            created += 1
        # Credential indicators - dedup by source
        for indicator in self.session.execute(
            select(CredentialIndicator).where(CredentialIndicator.case_id == case_id)
        ).scalars().all():
            source_key = (
                f"credential:{indicator.indicator_type}:{indicator.artifact_id}:"
                f"{indicator.masked_value}"
            )
            existing = self.session.scalar(
                select(Finding).where(Finding.case_id == case_id, Finding.ai_question == source_key)
            )
            if existing is not None:
                continue
            title = f"Credential indicator: {indicator.indicator_type}"
            finding = Finding(
                case_id=case_id,
                title=title,
                description=f"Masked credential-like value {indicator.masked_value} in {indicator.source_ref}",
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                finding_id=finding_service._generate_finding_id(case_id),
                created_by_id=author_id,
                ai_question=source_key,
            )
            self.session.add(finding)
            if indicator.artifact_id is not None:
                from app.findings.models import FindingArtifactLink
                self.session.flush()
                link = FindingArtifactLink(finding_id=finding.id, artifact_id=indicator.artifact_id)
                self.session.add(link)
            created += 1
        self.session.flush()
        return created