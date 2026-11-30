"""Explainable deterministic anomaly indicators for case artifacts.

Every rule is deterministic, has a documented threshold and records the source
artifact reference, so a reviewer can see *why* an indicator was raised. The
rules never infer intent or guilt; they only describe measurable properties.

Observations are **upserted** by a content key derived from stable identity
fields (case, rule, artifact identity, source reference). Re-scanning updates
the existing row in place instead of deleting and recreating it, which keeps
historical decision IDs stable for lead linkage. Rows that stop being produced
are marked obsolete (via a ``status`` column when one is available, otherwise
via an idempotent text marker) and are never deleted.

Proposed migration for Master (not created here): add
``anomaly_observations.content_key VARCHAR(64)`` (indexed) and
``anomaly_observations.status VARCHAR(16) NOT NULL DEFAULT 'active'`` with a
unique constraint on ``(case_id, content_key)``. The code below detects those
columns at runtime and uses them when present.
"""
from __future__ import annotations

import hashlib
import math
import os
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.models import AnomalyObservation
from app.artifacts.models import Artifact

# Shared with the credential/watchlist/lead services. Never part of a content
# key, so marking a row obsolete cannot change its identity on the next scan.
OBSOLETE_MARKER = "\n[idfa:obsolete]"

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif"})
EXECUTABLE_EXTENSIONS = frozenset({".exe", ".dll", ".bat", ".ps1"})
MIN_ENTROPY_CHARS = 256
HIGH_ENTROPY_THRESHOLD = 7.5


def _supports_status() -> bool:
    return hasattr(AnomalyObservation, "status")


def _source_identity(artifact_id: int | None, source_ref: str | None) -> str:
    return f"artifact:{artifact_id}" if artifact_id is not None else f"source:{source_ref or ''}"


def _content_key(case_id: int, rule: str, artifact_id: int | None, source_ref: str | None) -> str:
    """Stable identity for one (case, rule, artifact) observation."""
    payload = "|".join((str(case_id), rule, _source_identity(artifact_id, source_ref)))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _row_key(row: AnomalyObservation) -> str:
    return _content_key(row.case_id, row.rule, row.artifact_id, row.source_ref)


def is_obsolete(row: AnomalyObservation) -> bool:
    """True when the row was produced by an earlier scan but not the current one."""
    if getattr(row, "status", None) == "obsolete":
        return True
    return OBSOLETE_MARKER in (row.description or "")


class AnomalyService:
    def __init__(self, session: Session):
        self.session = session

    def detect(self, case_id: int) -> int:
        """Upsert explainable anomaly observations; return rows created/updated."""
        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        existing = list(self.session.execute(
            select(AnomalyObservation).where(AnomalyObservation.case_id == case_id)
        ).scalars().all())
        by_key: dict[str, AnomalyObservation] = {}
        for row in existing:
            by_key.setdefault(_row_key(row), row)

        has_status = _supports_status()
        seen: set[str] = set()
        written = 0
        for artifact in artifacts:
            source_ref = artifact.artifact_id or artifact.source_path
            for rule, description, score in self._rules(artifact):
                key = _content_key(case_id, rule, artifact.id, source_ref)
                seen.add(key)
                row = by_key.get(key)
                if row is None:
                    row = AnomalyObservation(
                        case_id=case_id,
                        artifact_id=artifact.id,
                        rule=rule,
                        description=description,
                        score=score,
                        source_ref=source_ref,
                    )
                    if has_status:
                        row.status = "active"
                    if hasattr(row, "content_key"):
                        row.content_key = key
                    self.session.add(row)
                    by_key[key] = row
                    written += 1
                    continue
                # Preserve the row identity (id/created_at); refresh only the
                # derived explanation. Strip a previous obsolete marker first
                # so a reactivated observation reads cleanly.
                changed = False
                current_description = (row.description or "").split(OBSOLETE_MARKER)[0]
                if current_description != description:
                    row.description = description
                    changed = True
                if row.score != score:
                    row.score = score
                    changed = True
                if has_status and row.status == "obsolete":
                    row.status = "active"
                    changed = True
                if changed:
                    written += 1

        # Mark, never delete, observations that are no longer produced. This
        # preserves historical decisions and the leads derived from them.
        for key, row in by_key.items():
            if key in seen:
                continue
            if has_status:
                if row.status != "obsolete":
                    row.status = "obsolete"
            elif OBSOLETE_MARKER not in (row.description or ""):
                row.description = (row.description or "") + OBSOLETE_MARKER
        self.session.flush()
        return written

    def _rules(self, artifact: Artifact) -> list[tuple[str, str, float]]:
        """Return (rule, human-readable explanation, score) tuples.

        Scores are fixed, documented weights -- they rank an indicator for
        review, they are not probabilities and never assert wrongdoing.
        """
        results: list[tuple[str, str, float]] = []
        name = artifact.name or ""
        ext = os.path.splitext(name)[1].lower()
        artifact_type = (getattr(artifact, "artifact_type", None) or "")
        artifact_type = getattr(artifact_type, "value", artifact_type)
        content = artifact.content_text or ""

        # File extension / type mismatch heuristic.
        if ext in IMAGE_EXTENSIONS and "image" not in str(artifact_type).lower():
            results.append(("extension_type_mismatch", f"{name} has an image extension but artifact type is {artifact_type}.", 0.6))
        if ext in EXECUTABLE_EXTENSIONS:
            results.append(("executable_artifact", f"{name} is an executable or script.", 0.4))

        # Empty or zero-size artifact.
        if (artifact.source_size or 0) == 0:
            results.append(("zero_size", f"{name} has a recorded size of 0 bytes.", 0.5))

        # Timestamp inconsistency.
        created = artifact.created_time
        modified = artifact.modified_time
        if created is not None and modified is not None and modified < created:
            results.append(("timestamp_inversion", f"{name} has a modification time earlier than its creation time.", 0.7))

        # High-entropy content (compressed/encrypted is not automatically
        # suspicious; the explanation says so explicitly).
        if len(content) >= MIN_ENTROPY_CHARS:
            entropy = self._shannon_entropy(content[:4096])
            if entropy >= HIGH_ENTROPY_THRESHOLD:
                results.append((
                    "high_entropy",
                    f"{name} content entropy is {entropy:.2f} (>= {HIGH_ENTROPY_THRESHOLD}), "
                    "consistent with compressed or encrypted data; verify before interpreting.",
                    0.5,
                ))

        # Duplicate-content indicator handled by relationship graph; flag here too.
        if not content.strip() and (artifact.source_size or 0) > 0:
            results.append(("no_extracted_text", f"{name} has recorded size but no extracted text.", 0.3))

        return results

    @staticmethod
    def _shannon_entropy(text: str) -> float:
        if not text:
            return 0.0
        counts = Counter(text)
        length = len(text)
        entropy = 0.0
        for count in counts.values():
            probability = count / length
            if probability > 0:
                entropy -= probability * math.log2(probability)
        return entropy
