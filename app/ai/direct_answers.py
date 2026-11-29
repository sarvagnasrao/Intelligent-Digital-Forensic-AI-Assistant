"""Deterministic, database-backed answers for clearly factual questions.

These answers never call an LLM. They return a plain-text answer (or None when
the question is not a simple factual lookup) so the caller can fall back to the
evidence-grounded AI path.
"""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.artifacts.models import Artifact
from app.cases.models import Case
from app.evidence.models import Evidence, EvidenceHash, HashAlgorithm


def _case(db: Session, case_id: int) -> Case | None:
    return db.get(Case, case_id)


def try_direct_answer(db: Session, case_id: int, question: str) -> Optional[str]:
    q = question.strip().lower()
    if not q or not _case(db, case_id):
        return None

    # 1. SHA-256 of a named evidence item.
    m = re.search(r"(?:sha[- ]?256|hash)\s+(?:of|for)\s+evidence\s+([A-Za-z0-9_-]+)", q)
    if m:
        eid = m.group(1)
        ev = db.scalar(
            select(Evidence).where(Evidence.case_id == case_id, Evidence.evidence_id == eid)
        )
        if ev is not None:
            h = db.scalar(
                select(EvidenceHash).where(
                    EvidenceHash.evidence_id == ev.id,
                    EvidenceHash.algorithm == HashAlgorithm.SHA256,
                    EvidenceHash.is_reference.is_(True),
                )
            )
            if h is None:
                h = db.scalar(
                    select(EvidenceHash).where(
                        EvidenceHash.evidence_id == ev.id,
                        EvidenceHash.algorithm == HashAlgorithm.SHA256,
                    )
                )
            if h is not None:
                return f"SHA-256 (recorded) for evidence {ev.evidence_id}: {h.hash_value}"
            return f"No SHA-256 hash record is stored for evidence {ev.evidence_id}."
        return f"No evidence item with ID {eid} exists in this case."

    # 2. Artifact count.
    if re.search(r"how many artifacts", q):
        n = db.scalar(select(func.count()).select_from(Artifact).where(Artifact.case_id == case_id)) or 0
        return f"This case currently has {n} extracted artifact(s)."

    # 3. Size of a named artifact/file.
    m = re.search(r"(?:size|length)\s+(?:of|for)\s+(?:file|artifact)\s+(.+)", q)
    if m:
        name = m.group(1).strip().rstrip("?").strip()
        art = db.scalar(
            select(Artifact).where(Artifact.case_id == case_id, Artifact.name.ilike(name))
        )
        if art is not None and art.source_size is not None:
            return f"Recorded size of {art.name}: {art.source_size} bytes."
        if art is not None:
            return f"No size is recorded for {art.name}."
        return f"No artifact named {name!r} exists in this case."

    # 4. Evidence items with completed examination.
    if re.search(r"which evidence items have completed examination", q):
        from app.examination.models import ExaminationJob, JobStatus

        rows = db.scalars(
            select(Evidence.evidence_id).join(
                ExaminationJob, ExaminationJob.evidence_id == Evidence.id
            ).where(
                Evidence.case_id == case_id,
                ExaminationJob.status == JobStatus.COMPLETED,
            )
        ).all()
        if rows:
            return "Evidence items with a completed examination: " + ", ".join(sorted(set(rows))) + "."
        return "No evidence item has a completed examination yet."

    return None
