"""Targeted correlation between structured case memory and existing evidence."""
from __future__ import annotations

import re
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.models import CaseMemory, CaseMemoryLead
from app.artifacts.models import Artifact
from app.evidence.models import Evidence
from app.findings.models import Finding, FindingOrigin, FindingStatus


def normalize_identifier(value: str) -> str:
    """Canonical form for an identifier so aliases correlate consistently."""
    token = (value or "").strip().casefold()
    if not token:
        return ""
    # Email local parts are case-sensitive in theory but case-insensitive in
    # every practical forensic corpus; domains always are.
    if "@" in token and token.count("@") == 1:
        local, domain = token.split("@", 1)
        return f"{local}@{domain.strip('.')}"
    # Hex digests and IPv4 addresses only differ by case/leading whitespace.
    if re.fullmatch(r"[0-9a-f]{32,64}", token):
        return token
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", token):
        return token
    # Phone-like and device identifiers: drop separators used for readability.
    if re.fullmatch(r"[+()\d .-]{7,}", token) and any(ch.isdigit() for ch in token):
        return re.sub(r"[() .-]", "", token)
    return re.sub(r"\s+", " ", token)


def extract_identifiers(text: str) -> list[str]:
    """Return normalized, de-duplicated identifiers from free text."""
    return sorted({normalize_identifier(value) for value in _identifiers(text)} - {""})


def _identifiers(text: str) -> list[str]:
    found = set()
    for pattern in (
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        r"\b[0-9a-fA-F]{32,64}\b",
        r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
        r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b",
        r"\b(?:Inc|Corp|LLC|Ltd|Co)\b",
    ):
        for match in re.finditer(pattern, text):
            found.add(normalize_identifier(match.group(0)))
    for token in re.findall(r"\b[A-Za-z0-9_-]{4,}\b", text):
        if any(ch.isdigit() for ch in token):
            found.add(normalize_identifier(token))
    return sorted(value for value in found if value)


def correlate_memory(session: Session, case_id: int, memory_id: int) -> int:
    """Search existing evidence for a memory's identifiers and create draft leads.

    Returns the number of leads created. Bounded and idempotent by memory id.
    """
    memory = session.get(CaseMemory, memory_id)
    if memory is None or memory.case_id != case_id or memory.status != "active":
        return 0

    identifiers = extract_identifiers(memory.content)
    if memory.extracted_identifiers:
        identifiers = sorted(set(
            identifiers + [normalize_identifier(v) for v in memory.extracted_identifiers.split(",")]
        ) - {""})

    if not identifiers:
        return 0

    # Exact-identifier FTS search across artifacts.
    leads_created = 0
    for identifier in identifiers[:10]:
        stmt = (
            select(Artifact)
            .join(Evidence, Artifact.evidence_id == Evidence.id)
            .where(
                Artifact.case_id == case_id,
                Evidence.case_id == case_id,
                Evidence.removed_at.is_(None),
                Artifact.content_text.ilike(f"%{identifier}%"),
            )
            .limit(20)
        )
        artifacts = list(session.execute(stmt).scalars().all())
        if not artifacts:
            continue

        # Dedup: skip if a finding already references this memory+identifier.
        source_key = f"memory:{memory_id}:{identifier}"
        existing = session.scalar(
            select(Finding).where(
                Finding.case_id == case_id,
                Finding.ai_question == source_key,
            )
        )
        if existing is not None:
            continue

        citations = [
            {
                "artifact_id": a.artifact_id,
                "name": a.name,
                "excerpt": (a.content_text or "")[:240],
            }
            for a in artifacts[:5]
        ]
        from app.findings.service import FindingService

        finding_service = FindingService(session)
        finding_id = finding_service._generate_finding_id(case_id)
        author_id = memory.author_id
        if author_id is None:
            continue
        finding = Finding(
            finding_id=finding_id,
            case_id=case_id,
            title=f"Memory lead: {identifier}",
            description=(
                f"Investigator memory mentions '{identifier}'. "
                f"Found in {len(artifacts)} artifact(s). Verify relevance."
            ),
            status=FindingStatus.DRAFT,
            origin=FindingOrigin.AI_SUGGESTED,
            ai_citations_json=__import__("json").dumps(citations),
            created_by_id=author_id,
            ai_question=source_key,
        )
        session.add(finding)
        session.flush()
        for artifact in artifacts[:5]:
            from app.findings.models import FindingArtifactLink

            session.add(FindingArtifactLink(finding_id=finding.id, artifact_id=artifact.id))
        session.add(CaseMemoryLead(memory_id=memory_id, finding_id=finding.id, relation="supports"))
        leads_created += 1

    session.flush()
    return leads_created


def reconsider_leads_for_memory(session: Session, case_id: int, memory_id: int) -> int:
    """Re-evaluate leads linked to a corrected or rejected memory.

    Marks dependent leads for reconsideration and re-runs correlation
    for the corrected memory. Returns number of leads updated.
    """
    from sqlalchemy import select

    # Leads explicitly linked to this memory.
    linked_finding_ids = session.scalars(
        select(CaseMemoryLead.finding_id).where(CaseMemoryLead.memory_id == memory_id)
    ).all()
    updated = 0
    memory = session.get(CaseMemory, memory_id)
    corrected_ids = set(extract_identifiers(memory.content)) if memory is not None else set()
    if memory is not None and memory.extracted_identifiers:
        corrected_ids.update(
            normalize_identifier(value) for value in memory.extracted_identifiers.split(",")
        )
    corrected_ids.discard("")
    from app.findings.models import FindingArtifactLink, FindingStatus

    def record_reconsideration(outcome: str, reason: str) -> None:
        from app.analysis.models import LeadReconsideration
        duplicate = session.scalar(select(LeadReconsideration).where(
            LeadReconsideration.case_id == case_id,
            LeadReconsideration.memory_id == memory_id,
            LeadReconsideration.finding_id == finding_id,
            LeadReconsideration.outcome == outcome,
        ))
        if duplicate is None:
            session.add(LeadReconsideration(
                case_id=case_id, memory_id=memory_id, finding_id=finding_id,
                outcome=outcome, reason=reason,
            ))

    for finding_id in linked_finding_ids:
        finding = session.get(Finding, finding_id)
        if finding is None or finding.case_id != case_id:
            continue
        # Actual re-evaluation: check whether supporting artifacts still match
        # the corrected memory's identifiers.
        artifact_ids = session.scalars(
            select(FindingArtifactLink.artifact_id).where(FindingArtifactLink.finding_id == finding_id)
        ).all()
        still_supported = False
        for aid in artifact_ids:
            art = session.get(Artifact, aid)
            if art is None:
                continue
            text = art.content_text or ""
            if any(identifier in text for identifier in corrected_ids):
                still_supported = True
                break
        if not still_supported and artifact_ids:
            record_reconsideration(
                "unsupported", "No supporting artifact matches corrected memory identifiers"
            )
            # Create a mismatch lead documenting the unsupported association.
            mismatch_key = f"mismatch:{memory_id}:{finding_id}"
            if session.scalar(select(Finding).where(Finding.case_id == case_id, Finding.ai_question == mismatch_key)) is None:
                from app.findings.service import FindingService
                fs = FindingService(session)
                session.add(Finding(
                    finding_id=fs._generate_finding_id(case_id),
                    case_id=case_id,
                    title="Corrected memory mismatch",
                    description=(
                        f"Lead '{finding.title}' was linked to a memory that has since been corrected; "
                        "no supporting artifact still matches the corrected identifiers. Verify manually."
                    ),
                    status=FindingStatus.DRAFT,
                    origin=FindingOrigin.AI_SUGGESTED,
                    created_by_id=finding.created_by_id,
                    ai_question=mismatch_key,
                ))
            # Never overwrite verified or rejected investigator decisions.
            if finding.status not in (FindingStatus.VERIFIED, FindingStatus.REJECTED):
                finding.status = FindingStatus.DRAFT
            updated += 1
        elif still_supported:
            record_reconsideration(
                "supported", "Supporting artifact matches corrected memory identifiers"
            )
            updated += 1
        else:
            record_reconsideration(
                "preserved", "No source artifacts to re-evaluate; decision preserved"
            )
    # Also handle superseded memories
    superseded = session.scalars(
        select(CaseMemory).where(CaseMemory.superseded_by_id == memory_id)
    ).all()
    for old_memory in superseded:
        updated += reconsider_leads_for_memory(session, case_id, old_memory.id)
    session.flush()
    return updated


def relevant_memories(session: Session, case_id: int, question: str | None = None, limit: int = 8):
    """Return active memories most relevant to a question, falling back to recent."""
    from sqlalchemy import select

    memories = session.scalars(
        select(CaseMemory).where(
            CaseMemory.case_id == case_id,
            CaseMemory.status == "active",
        ).order_by(CaseMemory.id.desc())
    ).all()
    if not question:
        return list(memories[:limit])
    q_tokens = {token.lower() for token in question.split() if len(token) > 3}
    scored = []
    for memory in memories:
        content_tokens = {token.lower() for token in (memory.content or "").split()}
        overlap = len(q_tokens & content_tokens)
        scored.append((overlap, memory))
    scored.sort(key=lambda item: (item[0], item[1].id), reverse=True)
    return [memory for _, memory in scored[:limit]]
