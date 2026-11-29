"""Unify analytical observations into reviewable investigative leads."""
from __future__ import annotations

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
        # Anomalies
        for obs in self.session.execute(
            select(AnomalyObservation).where(AnomalyObservation.case_id == case_id)
        ).scalars().all():
            title = f"Anomaly lead: {obs.rule}"
            if self.session.scalar(select(Finding).where(Finding.case_id == case_id, Finding.title == title)) is not None:
                continue
            finding = Finding(
                case_id=case_id,
                title=title,
                description=f"{obs.description}\nSource: {obs.source_ref}",
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                finding_id=finding_service._generate_finding_id(case_id),
                created_by_id=author_id,
            )
            self.session.add(finding)
            created += 1
        # Contradictions
        for obs in self.session.execute(
            select(ContradictionObservation).where(ContradictionObservation.case_id == case_id)
        ).scalars().all():
            title = f"Contradiction lead: {obs.subject or 'candidate'}"
            if self.session.scalar(select(Finding).where(Finding.case_id == case_id, Finding.title == title)) is not None:
                continue
            finding = Finding(
                case_id=case_id,
                title=title,
                description=f"{obs.description}\nLeft: {obs.left_ref}\nRight: {obs.right_ref}",
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                finding_id=finding_service._generate_finding_id(case_id),
                created_by_id=author_id,
            )
            self.session.add(finding)
            created += 1
        # Watchlist matches
        for match in self.session.execute(
            select(WatchlistMatch).where(WatchlistMatch.case_id == case_id)
        ).scalars().all():
            title = "Watchlist lead: keyword match"
            # Dedup by artifact + watchlist would be better; keep simple.
            finding = Finding(
                case_id=case_id,
                title=title,
                description=f"Watchlist match in artifact {match.artifact_id}: {match.excerpt}",
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                finding_id=finding_service._generate_finding_id(case_id),
                created_by_id=author_id,
            )
            self.session.add(finding)
            created += 1
        # Credential indicators
        for indicator in self.session.execute(
            select(CredentialIndicator).where(CredentialIndicator.case_id == case_id)
        ).scalars().all():
            title = f"Credential indicator: {indicator.indicator_type}"
            if self.session.scalar(select(Finding).where(Finding.case_id == case_id, Finding.title == title)) is not None:
                continue
            finding = Finding(
                case_id=case_id,
                title=title,
                description=f"Masked credential-like value {indicator.masked_value} in {indicator.source_ref}",
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                finding_id=finding_service._generate_finding_id(case_id),
                created_by_id=author_id,
            )
            self.session.add(finding)
            created += 1
        self.session.flush()
        return created