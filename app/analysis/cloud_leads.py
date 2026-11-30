"""Slow, case-scoped cross-artifact review of completed cloud passages."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from sqlalchemy import func, or_, select, tuple_, update

from app.ai.models import AIChatMessage
from app.analysis.cloud_authorization import cloud_evidence_scope
from app.analysis.cloud_client import CloudAnalysisError, submit_passage
from app.analysis.cloud_queue import _case_passages, _passage_id, authorized_selection
from app.analysis.cloud_results import _object, _prose, _unique_object
from app.analysis.extractors import normalize_value
from app.analysis.models import CloudAnalysisPassage
from app.artifacts.models import Artifact, Entity, EntityType
from app.auth.models import User
from app.auth.service import AuthService
from app.config import get_config
from app.findings.models import Finding, FindingOrigin
from app.findings.service import FindingService

LEAD_MODE = "lead_focus"
REVIEW_INTERVAL = 20
LOCAL_SCAN_INTERVAL = 8
_STRONG_TYPES = frozenset({
    EntityType.EMAIL, EntityType.IP_ADDRESS, EntityType.MAC_ADDRESS, EntityType.HASH,
    EntityType.DEVICE_ID, EntityType.USERNAME, EntityType.PHONE, EntityType.CRYPTO_ADDRESS,
})
_FOCUS_SKIP = {"about", "between", "could", "evidence", "investigate", "there", "these", "those", "which", "would"}


@dataclass(frozen=True)
class Source:
    job_id: int
    passage_id: str
    artifact_pk: int
    artifact_id: str
    evidence_id: int
    start: int
    text: str


def _focus(session, case_id: int, scope: str) -> str:
    row = session.execute(
        select(AIChatMessage.content, AIChatMessage.citations_json)
        .where(AIChatMessage.case_id == case_id, AIChatMessage.mode == LEAD_MODE,
               AIChatMessage.role == "user")
        .order_by(AIChatMessage.id.desc()).limit(1)
    ).first()
    if row and json.loads(row.citations_json or "[]") == [{"cloud_evidence_scope": scope}]:
        return row.content[:1500]
    return ""


def _source(row, artifact) -> Source | None:
    text = (artifact.content_text or "")[row.char_start:row.char_end]
    if not text.strip() or _passage_id(artifact, row.char_start, text) != row.passage_id:
        return None
    return Source(row.job_id, row.passage_id, artifact.id, artifact.artifact_id,
                  artifact.evidence_id, row.char_start, text)


def _partner(session, case_id, anchor, result, focus):
    passage = CloudAnalysisPassage
    # Only compare with earlier sources. A new passage can still link to an
    # older one already reviewed, while the same pair isn't sent twice.
    ordered = _case_passages(case_id, passage, Artifact).where(
        passage.status == "completed", passage.artifact_id != anchor.artifact_id,
        tuple_(passage.job_id, passage.artifact_id, passage.char_start)
        < tuple_(anchor.job_id, anchor.artifact_id, anchor.char_start),
    ).order_by(passage.job_id.desc(), passage.artifact_id, passage.char_start)
    keys = [
        (kind, normalize_value(kind, value["value"]))
        for value in result["entities"]
        if (kind := EntityType(value["type"])) in _STRONG_TYPES
    ][:8]
    if keys:
        matches = (
            select(Entity.artifact_id, Entity.start_offset)
            .where(Entity.case_id == case_id, Entity.artifact_id != anchor.artifact_id,
                   tuple_(Entity.entity_type, Entity.normalized_value).in_(keys))
            .order_by(Entity.id).limit(12)
        )
        for artifact_id, offset in session.execute(matches):
            if offset is not None:
                match = session.execute(ordered.where(
                    passage.artifact_id == artifact_id,
                    passage.char_start <= offset, passage.char_end > offset,
                ).limit(1)).first()
                if match:
                    return match
    terms = list(dict.fromkeys(
        term for term in re.findall(r"[\w.-]{5,}", focus.casefold()) if term not in _FOCUS_SKIP
    ))[:6]
    searchable = json.dumps(result, ensure_ascii=False).casefold()
    terms = [term for term in terms if term in searchable][:3]
    if not terms:
        return None
    candidates = ordered.with_only_columns(passage.job_id, passage.passage_id, passage.result_json).limit(32)
    for job_id, passage_id, output in session.execute(candidates):
        if any(term in (output or "").casefold() for term in terms):
            return session.execute(ordered.where(
                passage.job_id == job_id, passage.passage_id == passage_id,
            ).limit(1)).first()
    return None


def _validated_finding(raw: str, sources: dict[str, Source]) -> dict | None:
    try:
        item = _object(json.loads(raw, object_pairs_hook=_unique_object), "finding")["finding"]
        if item is None:
            return None
        item = _object(item, "title", "description", "citations")
        citations = item["citations"]
        if not isinstance(citations, list) or len(citations) != 2:
            raise ValueError
        linked = {}
        for citation in citations:
            citation = _object(citation, "passage_id", "excerpt")
            identifier, excerpt = citation["passage_id"], citation["excerpt"]
            if not isinstance(identifier, str) or identifier in linked or identifier not in sources:
                raise ValueError
            if not isinstance(excerpt, str) or not excerpt.strip() or len(excerpt) > 800:
                raise ValueError
            source = sources[identifier]
            offset = source.text.find(excerpt)
            if offset < 0:
                raise ValueError
            linked[identifier] = (source, source.start + offset, excerpt)
        return {
            "title": _prose(item["title"], 256),
            "description": _prose(item["description"], 2000, multiline=True),
            "sources": list(linked.values()),
        }
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Cross-source reply did not contain two matching quotations.") from None


def _store_finding(session, case_id, user, selection, finding):
    records = sorted(finding["sources"], key=lambda entry: entry[0].artifact_pk)
    digest = hashlib.sha256(json.dumps([
        [source.artifact_pk, offset, excerpt] for source, offset, excerpt in records
    ]).encode("utf-8")).hexdigest()
    if session.scalar(select(Finding.id).where(
        Finding.case_id == case_id,
        Finding.ai_citations_json.contains(f'"cloud_lead_id": "{digest}"'),
    ).limit(1)):
        return
    citations = [{
        "db_id": source.artifact_pk, "artifact_id": source.artifact_id,
        "evidence_id": source.evidence_id, "passage_id": source.passage_id,
        "char_start": offset, "char_end": offset + len(excerpt), "snippet": excerpt,
        "cloud_lead_id": digest, "provider": selection["connection_name"],
        "model": selection["model"],
    } for source, offset, excerpt in records]
    service = FindingService(session)
    draft = service.create_finding(
        case_id, finding["title"], finding["description"], user,
        conclusion="Unverified cross-source lead. Review both sources and alternative explanations.",
        origin=FindingOrigin.AI_SUGGESTED, ai_model=selection["model"], ai_citations=citations,
    )
    for citation in citations:
        service.link_artifact(draft.id, citation["db_id"], relevance="contextual",
                              cited_in_ai=True, actor=user)


async def review_next(session, case_id: int, user_id: int, interrupted) -> int:
    """Review at most one anchor during this turn. Return the cooldown in seconds."""
    selection = authorized_selection(session, case_id)
    actor = session.get(User, user_id)
    if selection is None or interrupted() or not AuthService(session).user_can_write_case(actor, case_id):
        return REVIEW_INTERVAL
    scope = cloud_evidence_scope(selection)
    focus = _focus(session, case_id, scope)
    revision = hashlib.sha256(json.dumps([scope, focus]).encode("utf-8")).hexdigest()
    passage = CloudAnalysisPassage
    reviewed = func.json_extract(passage.result_json, "$.lead_review.revision")
    available = _case_passages(case_id, passage, Artifact).where(
        passage.status == "completed", passage.result_json.is_not(None),
        or_(reviewed.is_(None), reviewed != revision),
    )
    row = session.execute(available.order_by(
        passage.job_id, passage.artifact_id, passage.char_start,
    ).limit(1)).first()
    if not row:
        return REVIEW_INTERVAL
    anchor, artifact = row
    initial = anchor.result_json
    result = json.loads(initial)
    first = _source(anchor, artifact)
    match = _partner(session, case_id, anchor, result, focus) if first else None
    second = _source(*match) if match else None
    finding = None
    submitted = False
    if first and second:
        sources = {first.passage_id: first, second.passage_id: second}
        request_text = json.dumps({
            "case_focus": focus,
            "passages": [{"passage_id": source.passage_id, "text": source.text}
                         for source in sources.values()],
        }, ensure_ascii=False)
        if len(sources) == 2 and len(request_text) <= 20_000:
            batch_id = hashlib.sha256(":".join(sorted(sources)).encode("ascii")).hexdigest()
            session.commit()
            if interrupted():
                return REVIEW_INTERVAL
            # Lead generation discloses the same two passages as evidence
            # analysis, so it needs the exact purpose="evidence" consent too.
            # Check it immediately before transmission: a revocation since the
            # run began must stop this call, not merely discard its reply later.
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
                return REVIEW_INTERVAL
            submitted = True
            try:
                reply = await submit_passage(get_config(), case_id=case_id, selection=selection,
                                             passage_id=batch_id, text=request_text, task="correlation")
                finding = _validated_finding(reply, sources)
            except CloudAnalysisError as exc:
                return max(120, exc.retry_after_seconds or 0)
            except ValueError:
                result["lead_review"] = {"revision": revision, "status": "invalid reply"}

    result.setdefault("lead_review", {})
    if result["lead_review"].get("revision") != revision:
        result["lead_review"] = {"revision": revision, "status": "reviewed"}
    if interrupted():
        return REVIEW_INTERVAL
    # Reserve the anchor transactionally before rechecking the destination and
    # sources. If anything changed in flight, discard the reply without a draft.
    claimed = session.execute(update(passage).where(
        passage.job_id == anchor.job_id, passage.passage_id == anchor.passage_id,
        passage.result_json == initial, passage.status == "completed",
    ).values(result_json=json.dumps(result)))
    if not claimed.rowcount:
        return REVIEW_INTERVAL
    current = authorized_selection(session, case_id)
    actor = session.get(User, user_id, populate_existing=True)
    if (interrupted() or current is None or cloud_evidence_scope(current) != scope
            or _focus(session, case_id, scope) != focus
            or not AuthService(session).user_can_write_case(actor, case_id)):
        session.rollback()
        return REVIEW_INTERVAL
    for source in (first, second):
        if source is None:
            continue
        fresh = session.execute(_case_passages(case_id, passage, Artifact).where(
            passage.job_id == source.job_id, passage.passage_id == source.passage_id,
            passage.status == "completed",
        ).execution_options(populate_existing=True)).one_or_none()
        if fresh is None or _source(*fresh) != source:
            session.rollback()
            return REVIEW_INTERVAL
    if finding:
        _store_finding(session, case_id, actor, selection, finding)
    session.commit()
    return REVIEW_INTERVAL if submitted else LOCAL_SCAN_INTERVAL
