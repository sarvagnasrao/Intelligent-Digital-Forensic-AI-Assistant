"""Validate cloud passage annotations and store their unverified case leads."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import TYPE_CHECKING

from sqlalchemy import or_, select

from app.analysis.extractors import MAX_ENTITY_VALUE, normalize_value
from app.artifacts.models import Artifact, Entity, EntityType
from app.auth.models import User
from app.auth.service import AuthService
from app.evidence.models import Evidence
from app.findings.models import Finding, FindingOrigin
from app.findings.service import FindingService

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.analysis.models import AnalysisJob


MAX_CLOUD_JSON_BYTES = 32_768
MAX_CLOUD_EXCERPT_CHARS = 800
MAX_CLOUD_ENTITIES = 25
MAX_CLOUD_RELATIONSHIPS = 12
MAX_CLOUD_FINDINGS = 8
CLOUD_ENTITY_EXTRACTOR = "cloud_llm"

_INVALID_JSON = "Cloud response is not valid JSON."
_INVALID_SCHEMA = "Cloud response does not match the annotation schema."
_INVALID_SOURCE = "Cloud annotation does not match its source passage."
_INVALID_RELATION = "Cloud relationship lacks a directly quoted subject, predicate and object."

_ENTITY_ALIASES = {
    "account": EntityType.USERNAME,
    "device": EntityType.DEVICE_ID,
    "financial_entity": EntityType.ORGANIZATION,
    "handle": EntityType.USERNAME,
    "organisation": EntityType.ORGANIZATION,
    "service": EntityType.ORGANIZATION,
}

# Exact, action-bearing predicates only. Connectors such as "and", punctuation,
# and generic labels such as "related to" cannot turn mentions into assertions.
# This is a conservative lexical check; it does not interpret source claims.
CLOUD_RELATION_PREDICATES = frozenset({
    "assigned to", "authored", "belongs to", "called", "communicated with",
    "contacted", "contains", "copied", "created", "deleted", "downloaded",
    "emailed", "employed", "forwarded", "has access to", "installed",
    "is assigned to", "is employed by", "is listed as", "logged in as",
    "manages", "met", "modified", "operates", "owned", "owns", "paid",
    "received", "reports to", "sent", "sent a message to", "sent an email to",
    "shared", "signed", "transferred", "uploaded", "used", "visited",
    "works at", "works for", "wrote",
})

_ACTIVE_MARKUP = re.compile(r"<|!?\[[^\]]*\]\s*[\(:]")


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError(_INVALID_JSON)
    return result


def _unexpected_number(_literal: str) -> None:
    raise ValueError(_INVALID_JSON)


def _object(value: object, *keys: str) -> dict:
    if not isinstance(value, dict) or value.keys() != set(keys):
        raise ValueError(_INVALID_SCHEMA)
    return value


def _array(value: object, limit: int) -> list:
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(_INVALID_SCHEMA)
    return value


def _string(
    value: object, limit: int, *, multiline: bool = False, literal: bool = False
) -> str:
    if not isinstance(value, str) or len(value) > limit or not value.strip():
        raise ValueError(_INVALID_SCHEMA)
    for char in value:
        if multiline and char in "\r\n\t":
            continue
        category = unicodedata.category(char)
        if category in {"Cc", "Cs", "Zl", "Zp"} or (
            category == "Cf" and char not in "\u200c\u200d"
        ):
            raise ValueError(_INVALID_SCHEMA)
    return value if literal else value.strip()


def _prose(value: object, limit: int, *, multiline: bool = False) -> str:
    text = _string(value, limit, multiline=multiline)
    # Existing findings views can detect and render Markdown. Keep generated
    # prose out of HTML and active Markdown link/image syntax.
    if _ACTIVE_MARKUP.search(text):
        raise ValueError(_INVALID_SCHEMA)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _excerpt(record: dict, text: str) -> dict:
    excerpt = _string(
        record["excerpt"], MAX_CLOUD_EXCERPT_CHARS, multiline=True, literal=True
    )
    start = text.find(excerpt)
    if start < 0:
        raise ValueError(_INVALID_SOURCE)
    return {"excerpt": excerpt, "excerpt_start": start, "excerpt_end": start + len(excerpt)}


def _term_pattern(value: str) -> str:
    # Avoid grounding "Ann" in "Joanne" or a prefix of another identifier.
    return rf"(?<!\w){re.escape(value)}(?!\w)"


def _match_excerpt(pattern: str, text: str, source: dict) -> re.Match[str] | None:
    end = source["excerpt_end"]
    # Leave one character past the quote visible to lookahead; a clipped
    # excerpt cannot manufacture a word boundary in the original passage.
    match = re.compile(pattern).search(text, source["excerpt_start"], end + 1)
    return match if match is not None and match.end() <= end else None


def _entity(record: dict, text: str) -> dict:
    item = _object(record, "type", "value", "excerpt")
    kind = _string(item["type"], 32).lower()
    entity_type = _ENTITY_ALIASES.get(kind)
    if entity_type is None:
        try:
            entity_type = EntityType(kind)
        except ValueError:
            raise ValueError(_INVALID_SCHEMA) from None
    value = _string(item["value"], MAX_ENTITY_VALUE)
    if not 0 < len(normalize_value(entity_type, value)) <= MAX_ENTITY_VALUE:
        raise ValueError(_INVALID_SCHEMA)
    source = _excerpt(item, text)
    match = _match_excerpt(_term_pattern(value), text, source)
    if match is None:
        raise ValueError(_INVALID_SOURCE)
    return {
        "type": entity_type.value,
        "value": value,
        **source,
        "value_start": match.start(),
        "value_end": match.end(),
    }


def _relationship(record: dict, text: str) -> dict:
    item = _object(record, "subject", "predicate", "object", "excerpt")
    subject = _string(item["subject"], MAX_ENTITY_VALUE)
    predicate = _string(item["predicate"], 40)
    object_value = _string(item["object"], MAX_ENTITY_VALUE)
    source = _excerpt(item, text)
    clause = rf"{_term_pattern(subject)}[ \t]+{re.escape(predicate)}[ \t]+{_term_pattern(object_value)}"
    if predicate.lower() not in CLOUD_RELATION_PREDICATES or not _match_excerpt(clause, text, source):
        raise ValueError(_INVALID_RELATION)
    return {"subject": subject, "predicate": predicate, "object": object_value, **source}


def _finding(record: dict, text: str) -> dict:
    item = _object(record, "title", "description", "excerpt")
    return {
        "title": _prose(item["title"], 256),
        "description": _prose(item["description"], 2_000, multiline=True),
        **_excerpt(item, text),
    }


def validate_cloud_output(passage_id: str, text: str, raw: str) -> dict:
    """Validate one response; excerpt and value offsets index the input passage.

    Offsets are zero-based, with an exclusive end. Repeated literal excerpts
    resolve to their first occurrence in the passage. Validation checks the
    source text and response structure, and never verifies an interpretation.
    """
    if not isinstance(raw, str) or len(raw) > MAX_CLOUD_JSON_BYTES:
        raise ValueError(_INVALID_SCHEMA)
    try:
        if len(raw.encode("utf-8")) > MAX_CLOUD_JSON_BYTES:
            raise ValueError(_INVALID_SCHEMA)
    except UnicodeEncodeError:
        raise ValueError(_INVALID_JSON) from None
    try:
        decoded = json.loads(
            raw,
            object_pairs_hook=_unique_object,
            parse_int=_unexpected_number,
            parse_float=_unexpected_number,
            parse_constant=_unexpected_number,
        )
    except (ValueError, RecursionError):
        raise ValueError(_INVALID_JSON) from None

    payload = _object(decoded, "passage_id", "summary", "entities", "relationships", "findings")
    echoed_id = _string(payload["passage_id"], 256, literal=True)
    if echoed_id != passage_id:
        raise ValueError("Cloud response passage ID does not match.")

    summary = None
    if payload["summary"] is not None:
        item = _object(payload["summary"], "text", "excerpt")
        summary = {
            "text": _prose(item["text"], 1_500, multiline=True),
            **_excerpt(item, text),
        }
    return {
        "passage_id": echoed_id,
        "summary": summary,
        "entities": [_entity(item, text) for item in _array(payload["entities"], MAX_CLOUD_ENTITIES)],
        "relationships": [
            _relationship(item, text)
            for item in _array(payload["relationships"], MAX_CLOUD_RELATIONSHIPS)
        ],
        "findings": [_finding(item, text) for item in _array(payload["findings"], MAX_CLOUD_FINDINGS)],
    }


def _store_entities(session: Session, artifact: Artifact, start: int, items: list[dict]) -> None:
    if not items:
        return
    candidates = [
        (EntityType(item["type"]), item)
        for item in items
    ]
    normalized_values = {normalize_value(kind, item["value"]) for kind, item in candidates}
    existing = {
        (kind, normalized or normalize_value(kind, value))
        for kind, value, normalized in session.execute(
            select(Entity.entity_type, Entity.value, Entity.normalized_value).where(
                Entity.artifact_id == artifact.id,
                Entity.case_id == artifact.case_id,
                Entity.entity_type.in_({kind for kind, _ in candidates}),
                or_(
                    Entity.normalized_value.in_(normalized_values),
                    Entity.normalized_value.is_(None),
                    Entity.normalized_value == "",
                ),
            )
        )
    }
    for kind, item in candidates:
        value = item["value"]
        normalized = normalize_value(kind, value)
        key = (kind, normalized)
        if key in existing:
            continue
        existing.add(key)
        digest = hashlib.sha256(
            json.dumps([artifact.id, kind.value, normalized]).encode("ascii")
        ).hexdigest()[:32]
        session.add(Entity(
            entity_id=f"ENT-{artifact.case_id:04d}-{digest}",
            case_id=artifact.case_id,
            artifact_id=artifact.id,
            entity_type=kind,
            value=value,
            normalized_value=normalized,
            start_offset=start + item["value_start"],
            end_offset=start + item["value_end"],
            context_snippet=item["excerpt"],
            confidence=0.0,
            extractor=CLOUD_ENTITY_EXTRACTOR,
        ))
    session.flush()


def _store_findings(
    session: Session, user: User, job: AnalysisJob, artifact: Artifact,
    passage_id: str, start: int, items: list[dict],
) -> None:
    service = FindingService(session)
    selection = json.loads(job.parameters_json or "{}").get("cloud_selection", {})
    for item in items:
        char_start = start + item["excerpt_start"]
        char_end = start + item["excerpt_end"]
        # Exclude the passage ID from deduplication: overlapping passages can
        # cite the same span. Keep the key even if an investigator edits a draft.
        digest = hashlib.sha256(json.dumps([
            artifact.id, char_start, char_end, item["excerpt"], item["title"], item["description"],
        ]).encode("ascii")).hexdigest()
        existing = session.scalar(
            select(Finding.id)
            .where(
                Finding.case_id == artifact.case_id,
                Finding.origin == FindingOrigin.AI_SUGGESTED,
                Finding.ai_citations_json.contains(f'"cloud_suggestion_id": "{digest}"'),
            )
            .limit(1)
        )
        if existing is not None:
            continue
        finding = service.create_finding(
            artifact.case_id,
            item["title"],
            item["description"],
            user,
            conclusion="Unverified cloud AI suggestion. Verify against the source artifact.",
            origin=FindingOrigin.AI_SUGGESTED,
            ai_model=selection.get("model"),
            ai_citations=[{
                "db_id": artifact.id,
                "artifact_id": artifact.artifact_id,
                "evidence_id": artifact.evidence_id,
                "job_id": job.job_id,
                "passage_id": passage_id,
                "char_start": char_start,
                "char_end": char_end,
                "snippet": item["excerpt"],
                "provenance": "cloud analysis of extracted artifact text",
                "connection_id": selection.get("connection_id"),
                "provider": selection.get("connection_name"),
                "model": selection.get("model"),
                "cloud_suggestion_id": digest,
            }],
        )
        service.link_artifact(
            finding.id, artifact.id, relevance="contextual", cited_in_ai=True, actor=user,
            notes=f"Cloud AI excerpt: extracted-text characters {char_start}–{char_end} (end exclusive).",
        )


def store_cloud_result(
    session: Session, user: User, job: AnalysisJob, artifact: Artifact,
    passage_id: str, start: int, result: dict,
) -> None:
    """Store projections after the caller reserves the passage in its write transaction.

    The caller owns commit and rollback, including the validated passage payload.
    Summary and relationship leads remain in that payload; the relationship graph
    has no type for quoted model assertions.
    """
    if (
        start < 0 or result["passage_id"] != passage_id
        or artifact.case_id != job.case_id or artifact.evidence_id != job.evidence_id
        or not session.scalar(select(Evidence.id).where(
            Evidence.id == artifact.evidence_id,
            Evidence.case_id == job.case_id,
            Evidence.removed_at.is_(None),
        ))
    ):
        raise ValueError(_INVALID_SOURCE)
    actor_id = getattr(user, "id", None)
    actor = session.get(User, actor_id, populate_existing=True) if actor_id is not None else None
    if actor is None or not AuthService(session).user_can_write_case(actor, job.case_id):
        raise PermissionError("An active user with write access to the case is required.")

    source_text = artifact.content_text or ""
    if start >= len(source_text):
        raise ValueError(_INVALID_SOURCE)
    annotations = [*result["entities"], *result["relationships"], *result["findings"]]
    if result["summary"] is not None:
        annotations.append(result["summary"])
    for item in annotations:
        char_start = start + item["excerpt_start"]
        char_end = start + item["excerpt_end"]
        if source_text[char_start:char_end] != item["excerpt"]:
            raise ValueError(_INVALID_SOURCE)

    _store_entities(session, artifact, start, result["entities"])
    _store_findings(session, actor, job, artifact, passage_id, start, result["findings"])
