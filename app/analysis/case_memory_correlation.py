"""Targeted correlation between structured case memory and existing evidence.

All functions are read/write helpers over a caller-owned :class:`Session`: they
only add/flush rows and never commit, so the caller keeps transaction ownership.
"""
from __future__ import annotations

import json
import re
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.models import CaseMemory, CaseMemoryLead
from app.artifacts.models import Artifact
from app.evidence.models import Evidence
from app.findings.models import Finding, FindingArtifactLink, FindingOrigin, FindingStatus

MAX_IDENTIFIERS = 10
MAX_MATCHES = 20
MAX_CITATIONS = 5

# Investigator shorthand for an alias ("aka", "also known as", ...). Aliases are
# treated as additional identifiers, never as verified identity claims.
_ALIAS_HINT = re.compile(
    r"\b(?:aka|also known as|alias|formerly|doing business as|d/b/a)\b\s*:?\s*(?P<alias>[^,;.\n]+)",
    re.IGNORECASE,
)
_PHONE_TOKEN = re.compile(r"[+()\d .-]{7,}")
_SEPARATORS = re.compile(r"[() .-]")


def normalize_identifier(value: str) -> str:
    """Canonical form for an identifier so aliases correlate consistently."""
    token = (value or "").strip().strip("'\"`.,;:()[]{}").casefold()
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
        return _SEPARATORS.sub("", token)
    return re.sub(r"\s+", " ", token)


def extract_identifiers(text: str) -> list[str]:
    """Return normalized, de-duplicated identifiers from free text."""
    return sorted({normalize_identifier(value) for value in _identifiers(text)} - {""})


def extract_aliases(text: str) -> list[str]:
    """Return normalized aliases explicitly declared in free text.

    An alias stays a correlation hint only: it is never promoted to a verified
    identity and never overwrites an investigator decision.
    """
    found = set()
    for match in _ALIAS_HINT.finditer(text or ""):
        alias = match.group("alias").strip().strip("'\"`.,;:()[]{}")
        normalized = normalize_identifier(alias)
        if normalized:
            found.add(normalized)
    return sorted(found)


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


def memory_identifiers(memory: CaseMemory) -> list[str]:
    """All normalized correlation keys for one memory (identifiers + aliases).

    Reuses the stored, already-extracted identifiers when present, but always
    re-normalizes them so legacy/free-text values compare consistently.
    """
    values = set(extract_identifiers(memory.content or ""))
    values.update(extract_aliases(memory.content or ""))
    if memory.extracted_identifiers:
        values.update(
            normalize_identifier(part)
            for part in memory.extracted_identifiers.split(",")
        )
    values.discard("")
    return sorted(values)[:MAX_IDENTIFIERS]


def text_matches_identifier(text: str, identifier: str) -> bool:
    """Compare an artifact's text with a normalized identifier.

    Handles both plain case-insensitive substring hits and readability variants
    of phone/device identifiers (e.g. ``555-0100`` vs ``5550100``).
    """
    if not text or not identifier:
        return False
    lowered = text.casefold()
    if identifier in lowered:
        return True
    return any(_SEPARATORS.sub("", token) == identifier for token in _PHONE_TOKEN.findall(lowered))


def _like_pattern(identifier: str) -> str:
    """Escape LIKE wildcards before searching artifact text."""
    escaped = identifier.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _matching_artifacts(session: Session, case_id: int, identifier: str) -> list[Artifact]:
    """Artifacts from active evidence whose text contains the identifier."""
    stmt = (
        select(Artifact)
        .join(Evidence, Artifact.evidence_id == Evidence.id)
        .where(
            Artifact.case_id == case_id,
            Evidence.case_id == case_id,
            Evidence.removed_at.is_(None),
            Artifact.content_text.ilike(_like_pattern(identifier), escape="\\"),
        )
        .order_by(Artifact.id)
        .limit(MAX_MATCHES)
    )
    return list(session.execute(stmt).scalars().all())


def _load_citations(finding: Finding) -> list[dict]:
    try:
        citations = json.loads(finding.ai_citations_json or "[]")
    except (TypeError, ValueError):
        return []
    return [entry for entry in citations if isinstance(entry, dict)] if isinstance(citations, list) else []


def _ensure_memory_lead(session: Session, memory_id: int, finding_id: int, relation: str) -> bool:
    """Add a dependency link once; existing links are never duplicated."""
    exists = session.scalar(
        select(CaseMemoryLead.id).where(
            CaseMemoryLead.memory_id == memory_id,
            CaseMemoryLead.finding_id == finding_id,
        )
    )
    if exists is not None:
        return False
    session.add(CaseMemoryLead(memory_id=memory_id, finding_id=finding_id, relation=relation))
    return True


def _append_new_evidence(
    session: Session,
    finding: Finding,
    artifacts: Iterable[Artifact],
    memory_id: int,
) -> int:
    """Append newly found artifact links to an existing draft lead.

    Verified/rejected findings are left untouched: they are investigator
    decisions. For undecided leads the new evidence is added (never replaced)
    to both ``finding_artifact_links`` and the citation list, and the memory
    dependency is ensured without duplication.
    """
    if finding.status in (FindingStatus.VERIFIED, FindingStatus.REJECTED):
        return 0

    linked_ids = set(
        session.scalars(
            select(FindingArtifactLink.artifact_id).where(
                FindingArtifactLink.finding_id == finding.id
            )
        ).all()
    )
    new_artifacts = [artifact for artifact in artifacts if artifact.id not in linked_ids][:MAX_CITATIONS]
    _ensure_memory_lead(session, memory_id, finding.id, "supports")
    if not new_artifacts:
        return 0

    for artifact in new_artifacts:
        session.add(FindingArtifactLink(finding_id=finding.id, artifact_id=artifact.id))

    citations = _load_citations(finding)
    known = {entry.get("artifact_id") for entry in citations}
    changed = False
    for artifact in new_artifacts:
        if artifact.artifact_id in known:
            continue
        citations.append(
            {
                "artifact_id": artifact.artifact_id,
                "name": artifact.name,
                "excerpt": (artifact.content_text or "")[:240],
            }
        )
        known.add(artifact.artifact_id)
        changed = True
    if changed:
        finding.ai_citations_json = json.dumps(citations, ensure_ascii=False)
    return len(new_artifacts)


def correlate_memory(session: Session, case_id: int, memory_id: int) -> int:
    """Correlate an active memory with existing evidence.

    Creates bounded, idempotent draft leads for normalized identifiers/aliases.
    When a lead for the same memory+identifier already exists, newly found
    artifacts are appended to it instead of being skipped. Returns the number
    of *new leads* created. Investigator decisions are never modified.
    """
    memory = session.get(CaseMemory, memory_id)
    if memory is None or memory.case_id != case_id or memory.status != "active":
        return 0

    identifiers = memory_identifiers(memory)
    if not identifiers:
        return 0

    leads_created = 0
    for identifier in identifiers:
        artifacts = _matching_artifacts(session, case_id, identifier)
        if not artifacts:
            continue

        source_key = f"memory:{memory_id}:{identifier}"
        existing = session.scalars(
            select(Finding).where(
                Finding.case_id == case_id,
                Finding.ai_question == source_key,
            )
        ).first()
        if existing is not None:
            # New evidence for a known lead: append, never skip or overwrite.
            _append_new_evidence(session, existing, artifacts, memory_id)
            continue

        author_id = memory.author_id
        if author_id is None:
            continue
        citations = [
            {
                "artifact_id": artifact.artifact_id,
                "name": artifact.name,
                "excerpt": (artifact.content_text or "")[:240],
            }
            for artifact in artifacts[:MAX_CITATIONS]
        ]
        from app.findings.service import FindingService

        finding_service = FindingService(session)
        finding = Finding(
            finding_id=finding_service._generate_finding_id(case_id),
            case_id=case_id,
            title=f"Memory lead: {identifier}",
            description=(
                f"Investigator memory mentions '{identifier}'. "
                f"Found in {len(artifacts)} artifact(s). Verify relevance."
            ),
            status=FindingStatus.DRAFT,
            origin=FindingOrigin.AI_SUGGESTED,
            ai_citations_json=json.dumps(citations, ensure_ascii=False),
            created_by_id=author_id,
            ai_question=source_key,
        )
        session.add(finding)
        session.flush()
        for artifact in artifacts[:MAX_CITATIONS]:
            session.add(FindingArtifactLink(finding_id=finding.id, artifact_id=artifact.id))
        _ensure_memory_lead(session, memory_id, finding.id, "supports")
        leads_created += 1

    session.flush()
    return leads_created


def _record_reconsideration(
    session: Session,
    case_id: int,
    memory_id: int,
    finding_id: int,
    outcome: str,
    reason: str,
) -> None:
    """Append a re-evaluation row only once per outcome, keeping history."""
    from app.analysis.models import LeadReconsideration

    duplicate = session.scalars(
        select(LeadReconsideration.id).where(
            LeadReconsideration.case_id == case_id,
            LeadReconsideration.memory_id == memory_id,
            LeadReconsideration.finding_id == finding_id,
            LeadReconsideration.outcome == outcome,
        )
    ).first()
    if duplicate is not None:
        return
    session.add(
        LeadReconsideration(
            case_id=case_id,
            memory_id=memory_id,
            finding_id=finding_id,
            outcome=outcome,
            reason=reason,
        )
    )


def _record_mismatch(
    session: Session,
    case_id: int,
    memory: CaseMemory,
    finding: Finding,
) -> bool:
    """Create one documented mismatch lead for a now-unsupported draft lead."""
    mismatch_key = f"mismatch:{memory.id}:{finding.id}"
    if session.scalars(
        select(Finding.id).where(
            Finding.case_id == case_id,
            Finding.ai_question == mismatch_key,
        )
    ).first() is not None:
        return False

    from app.findings.service import FindingService

    finding_service = FindingService(session)
    mismatch = Finding(
        finding_id=finding_service._generate_finding_id(case_id),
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
    )
    session.add(mismatch)
    session.flush()
    _ensure_memory_lead(session, memory.id, mismatch.id, "mismatch")
    return True


def _reconsider(session: Session, case_id: int, memory_id: int, visited: set[int]) -> int:
    memory = session.get(CaseMemory, memory_id)
    if memory is None or memory.case_id != case_id or memory_id in visited:
        return 0
    visited.add(memory_id)

    corrected_ids = set(memory_identifiers(memory))
    linked_finding_ids = list(
        session.scalars(
            select(CaseMemoryLead.finding_id).where(CaseMemoryLead.memory_id == memory_id)
        ).all()
    )
    updated = 0
    for finding_id in linked_finding_ids:
        finding = session.get(Finding, finding_id)
        if finding is None or finding.case_id != case_id:
            continue

        # Investigator decisions are preserved verbatim: no status change, no
        # new mismatch lead, only a non-destructive history entry.
        if finding.status in (FindingStatus.VERIFIED, FindingStatus.REJECTED):
            _record_reconsideration(
                session,
                case_id,
                memory_id,
                finding_id,
                "preserved",
                "Investigator decision preserved after memory correction",
            )
            continue

        artifact_ids = list(
            session.scalars(
                select(FindingArtifactLink.artifact_id).where(
                    FindingArtifactLink.finding_id == finding_id
                )
            ).all()
        )
        still_supported = False
        for aid in artifact_ids:
            artifact = session.get(Artifact, aid)
            if artifact is None:
                continue
            text = artifact.content_text or ""
            if any(text_matches_identifier(text, identifier) for identifier in corrected_ids):
                still_supported = True
                break

        if not still_supported and artifact_ids:
            _record_reconsideration(
                session,
                case_id,
                memory_id,
                finding_id,
                "unsupported",
                "No supporting artifact matches corrected memory identifiers",
            )
            if _record_mismatch(session, case_id, memory, finding):
                updated += 1
        elif still_supported:
            _record_reconsideration(
                session,
                case_id,
                memory_id,
                finding_id,
                "supported",
                "Supporting artifact matches corrected memory identifiers",
            )
            updated += 1
        else:
            _record_reconsideration(
                session,
                case_id,
                memory_id,
                finding_id,
                "preserved",
                "No source artifacts to re-evaluate; decision preserved",
            )

    # Follow the supersession chain without risking a cycle on corrupt data.
    superseded_ids = list(
        session.scalars(
            select(CaseMemory.id).where(CaseMemory.superseded_by_id == memory_id)
        ).all()
    )
    for old_memory_id in superseded_ids:
        updated += _reconsider(session, case_id, old_memory_id, visited)
    return updated


def reconsider_leads_for_memory(session: Session, case_id: int, memory_id: int) -> int:
    """Re-evaluate leads linked to a corrected or superseded memory.

    Records deduplicated re-evaluation history, documents unsupported draft
    leads with a mismatch finding, and preserves verified/rejected decisions.
    """
    updated = _reconsider(session, case_id, memory_id, set())
    session.flush()
    return updated


def relevant_memories(
    session: Session, case_id: int, question: str | None = None, limit: int = 8
) -> list[CaseMemory]:
    """Return active memories most relevant to a question, falling back to recent."""
    memories = list(
        session.scalars(
            select(CaseMemory).where(
                CaseMemory.case_id == case_id,
                CaseMemory.status == "active",
            ).order_by(CaseMemory.id.desc())
        ).all()
    )
    if not question or not memories:
        return memories[:limit]

    q_tokens = {normalize_identifier(token) for token in question.split() if len(token) > 3}
    scored = []
    for memory in memories:
        content_tokens = {normalize_identifier(token) for token in (memory.content or "").split()}
        overlap = len(q_tokens & content_tokens)
        identifiers = set(memory_identifiers(memory))
        alias_hits = sum(
            1
            for token in q_tokens
            if any(token in identifier or identifier in token for identifier in identifiers)
        )
        scored.append((overlap + alias_hits, memory.id, memory))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [memory for _, _, memory in scored[:limit]]
