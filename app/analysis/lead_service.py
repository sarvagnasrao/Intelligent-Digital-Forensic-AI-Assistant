"""Unify analytical observations into reviewable investigative leads.

Leads are draft findings created through ``FindingService`` and linked to the
artifacts that support them. Their identity comes from the *source content*
(rule/type plus stable artifact identity), never from an observation primary
key, so re-scans cannot duplicate leads. Existing findings -- especially
verified or rejected ones -- are never overwritten.

``reconsider`` records a structured ``LeadReconsideration`` for leads whose
source observation has become obsolete or superseded (for example after a case
memory correction) without silently changing an investigator's decision.
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.models import (
    AnomalyObservation,
    ContradictionObservation,
    CredentialIndicator,
    LeadReconsideration,
    WatchlistMatch,
)
from app.auth.models import Case, User
from app.findings.models import (
    Finding,
    FindingArtifactLink,
    FindingOrigin,
    FindingStatus,
)
from app.findings.service import FindingService

# Mirrors the markers written by the anomaly/credential/watchlist/contradiction
# services. Markers are excluded from lead identity so a status change cannot
# spawn a duplicate lead.
OBSOLETE_MARKER = "[idfa:obsolete]"
SUPERSEDED_MARKER = "[superseded by incremental analysis"


def _clean(value: str | None) -> str:
    if not value:
        return ""
    return value.split(OBSOLETE_MARKER)[0].split(SUPERSEDED_MARKER)[0]


def _is_obsolete(row: object) -> bool:
    if getattr(row, "status", None) == "obsolete":
        return True
    if getattr(row, "review_status", None) == "superseded":
        return True
    text = " ".join(
        str(getattr(row, field, "") or "")
        for field in ("description", "excerpt", "masked_value", "source_ref")
    )
    return OBSOLETE_MARKER in text or SUPERSEDED_MARKER in text


class LeadService:
    def __init__(self, session: Session):
        self.session = session

    def sync(self, case_id: int, created_by_id: int | None = None) -> int:
        """Create draft leads for active observations; return leads created."""
        created = 0
        case = self.session.get(Case, case_id)
        author_id = created_by_id or (case.created_by_id if case is not None else None)
        if author_id is None:
            return 0
        author = self.session.get(User, author_id)
        if author is not None and not author.is_active:
            author = None
        finding_service = FindingService(self.session)

        # Anomalies - content-built identity survives observation re-scans.
        for obs in self.session.execute(
            select(AnomalyObservation).where(AnomalyObservation.case_id == case_id)
        ).scalars().all():
            if _is_obsolete(obs):
                continue
            source_ref = _clean(obs.source_ref)
            source_key = f"anomaly:{obs.rule}:{obs.artifact_id}:{source_ref}"
            created += self._create_lead(
                case_id, source_key,
                f"Anomaly lead: {obs.rule}",
                f"{_clean(obs.description)}\nSource: {source_ref}",
                [obs.artifact_id], source_ref, author, author_id, finding_service,
            )

        # Contradictions - candidate_key is already stable across runs.
        for obs in self.session.execute(
            select(ContradictionObservation).where(ContradictionObservation.case_id == case_id)
        ).scalars().all():
            if _is_obsolete(obs):
                continue
            left_ref = _clean(obs.left_ref)
            right_ref = _clean(obs.right_ref)
            source_key = (
                f"contradiction:{getattr(obs, 'candidate_key', None) or ''}:"
                f"{left_ref}:{right_ref}"
            )
            created += self._create_lead(
                case_id, source_key,
                f"Contradiction lead: {obs.subject or 'candidate'}",
                f"{_clean(obs.description)}\nLeft: {left_ref}\nRight: {right_ref}",
                [obs.left_artifact_id, obs.right_artifact_id], left_ref,
                author, author_id, finding_service,
            )

        # Watchlist matches - watchlist id + artifact + excerpt is stable.
        for match in self.session.execute(
            select(WatchlistMatch).where(WatchlistMatch.case_id == case_id)
        ).scalars().all():
            if _is_obsolete(match):
                continue
            excerpt = _clean(match.excerpt)
            excerpt_hash = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()[:12]
            source_key = f"watchlist:{match.watchlist_id}:{match.artifact_id}:{excerpt_hash}"
            created += self._create_lead(
                case_id, source_key,
                "Watchlist lead: keyword match",
                f"Watchlist match in artifact {match.artifact_id}: {excerpt}",
                [match.artifact_id], excerpt, author, author_id, finding_service,
            )

        # Credential indicators - masked value only; never reveal the secret.
        for indicator in self.session.execute(
            select(CredentialIndicator).where(CredentialIndicator.case_id == case_id)
        ).scalars().all():
            if _is_obsolete(indicator):
                continue
            source_ref = _clean(indicator.source_ref)
            source_key = (
                f"credential:{indicator.indicator_type}:{indicator.artifact_id}:"
                f"{indicator.masked_value}"
            )
            created += self._create_lead(
                case_id, source_key,
                f"Credential indicator: {indicator.indicator_type}",
                f"Masked credential-like value {indicator.masked_value} in {source_ref}",
                [indicator.artifact_id], source_ref, author, author_id, finding_service,
            )
        self.session.flush()
        return created

    def _create_lead(
        self,
        case_id: int,
        source_key: str,
        title: str,
        description: str,
        artifact_ids: list[int | None],
        source_ref: str,
        author: User | None,
        author_id: int,
        finding_service: FindingService,
    ) -> int:
        """Create one evidence-linked draft finding, or reuse an existing one."""
        # AI-suggested leads are hypotheses, never verified facts. The marker is
        # part of the stored description so every consumer sees the limitation.
        description = f"{description}\nunverified lead hypothesis; verify against source evidence."
        # Dedup by stable source identity. A verified/rejected finding is simply
        # left alone: no update, no overwrite, no new row.
        if self.session.scalar(
            select(Finding).where(Finding.case_id == case_id, Finding.ai_question == source_key)
        ) is not None:
            return 0

        # One supporting artifact must produce one citation and one link. A
        # repeated source id would violate ``uq_finding_artifact_link`` on flush
        # (and leave the session needing a rollback); de-duplicate by identity
        # while preserving the original order of the provenance list.
        source_ids = list(dict.fromkeys(
            artifact_id for artifact_id in artifact_ids if artifact_id is not None
        ))
        citations = []
        for artifact_id in source_ids:
            citations.append({
                "artifact_id": artifact_id,
                "name": source_ref or f"artifact {artifact_id}",
                "excerpt": description[:240],
            })

        finding = None
        if author is not None:
            try:
                finding = finding_service.create_finding(
                    case_id=case_id,
                    title=title,
                    description=description,
                    created_by=author,
                    origin=FindingOrigin.AI_SUGGESTED,
                    ai_question=source_key,
                    ai_citations=citations,
                )
            except PermissionError:
                # Background analysis is system-initiated; preserve the
                # original behaviour when the recorded author lacks write
                # access, rather than losing the lead entirely.
                finding = None
        if finding is None:
            finding = Finding(
                finding_id=finding_service._generate_finding_id(case_id),
                case_id=case_id,
                title=title,
                description=description,
                status=FindingStatus.DRAFT,
                origin=FindingOrigin.AI_SUGGESTED,
                created_by_id=author_id,
                ai_question=source_key,
                ai_citations_json=json.dumps(citations),
            )
            self.session.add(finding)
            self.session.flush()

        for artifact_id in source_ids:
            if author is not None:
                try:
                    finding_service.link_artifact(finding.id, artifact_id, actor=author)
                    continue
                except (PermissionError, ValueError):
                    pass
            # Fallback link for evidence hidden from the writer-facing helper.
            duplicate = self.session.scalar(
                select(FindingArtifactLink).where(
                    FindingArtifactLink.finding_id == finding.id,
                    FindingArtifactLink.artifact_id == artifact_id,
                )
            )
            if duplicate is None:
                self.session.add(FindingArtifactLink(
                    finding_id=finding.id, artifact_id=artifact_id,
                ))
        self.session.flush()
        return 1

    def reconsider(self, case_id: int, memory_id: int | None = None) -> int:
        """Record reconsideration for leads whose source is obsolete/superseded.

        Called after a correction (case memory or re-scan). The investigator's
        status is never changed here: verified/rejected findings are recorded
        as ``preserved``, all others as ``unsupported`` and left for review.
        """
        stale_keys: set[str] = set()
        for obs in self.session.execute(
            select(AnomalyObservation).where(AnomalyObservation.case_id == case_id)
        ).scalars().all():
            if _is_obsolete(obs):
                stale_keys.add(f"anomaly:{obs.rule}:{obs.artifact_id}:{_clean(obs.source_ref)}")
        for obs in self.session.execute(
            select(ContradictionObservation).where(ContradictionObservation.case_id == case_id)
        ).scalars().all():
            if _is_obsolete(obs):
                stale_keys.add(
                    f"contradiction:{getattr(obs, 'candidate_key', None) or ''}:"
                    f"{_clean(obs.left_ref)}:{_clean(obs.right_ref)}"
                )
        for match in self.session.execute(
            select(WatchlistMatch).where(WatchlistMatch.case_id == case_id)
        ).scalars().all():
            if _is_obsolete(match):
                excerpt_hash = hashlib.sha256(_clean(match.excerpt).encode("utf-8")).hexdigest()[:12]
                stale_keys.add(
                    f"watchlist:{match.watchlist_id}:{match.artifact_id}:{excerpt_hash}"
                )
        for indicator in self.session.execute(
            select(CredentialIndicator).where(CredentialIndicator.case_id == case_id)
        ).scalars().all():
            if _is_obsolete(indicator):
                stale_keys.add(
                    f"credential:{indicator.indicator_type}:{indicator.artifact_id}:"
                    f"{indicator.masked_value}"
                )
        if not stale_keys:
            return 0

        updated = 0
        for finding in self.session.execute(
            select(Finding).where(
                Finding.case_id == case_id,
                Finding.origin == FindingOrigin.AI_SUGGESTED,
                Finding.ai_question.in_(list(stale_keys)),
            )
        ).scalars().all():
            outcome = (
                "preserved"
                if finding.status in (FindingStatus.VERIFIED, FindingStatus.REJECTED)
                else "unsupported"
            )
            conditions = [
                LeadReconsideration.case_id == case_id,
                LeadReconsideration.finding_id == finding.id,
                LeadReconsideration.outcome == outcome,
            ]
            conditions.append(
                LeadReconsideration.memory_id.is_(None)
                if memory_id is None
                else LeadReconsideration.memory_id == memory_id
            )
            if self.session.scalar(select(LeadReconsideration).where(*conditions)) is None:
                self.session.add(LeadReconsideration(
                    case_id=case_id,
                    memory_id=memory_id,
                    finding_id=finding.id,
                    outcome=outcome,
                    reason="Source observation is obsolete or superseded; decision left unchanged.",
                ))
            updated += 1
        self.session.flush()
        return updated
