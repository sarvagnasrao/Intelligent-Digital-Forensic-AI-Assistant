"""Explainable deterministic anomaly indicators for case artifacts."""
from __future__ import annotations

import math
import os
from collections import Counter

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analysis.models import AnomalyObservation
from app.artifacts.models import Artifact


class AnomalyService:
    def __init__(self, session: Session):
        self.session = session

    def detect(self, case_id: int) -> int:
        """Scan active artifacts and persist explainable anomaly observations."""
        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        # Replace previous observations for this case to avoid duplicates.
        self.session.execute(delete(AnomalyObservation).where(AnomalyObservation.case_id == case_id))
        written = 0
        for artifact in artifacts:
            for rule, description, score in self._rules(artifact):
                self.session.add(AnomalyObservation(
                    case_id=case_id,
                    artifact_id=artifact.id,
                    rule=rule,
                    description=description,
                    score=score,
                    source_ref=artifact.artifact_id or artifact.source_path,
                ))
                written += 1
        self.session.flush()
        return written

    def _rules(self, artifact: Artifact) -> list[tuple[str, str, float]]:
        results: list[tuple[str, str, float]] = []
        name = artifact.name or ""
        ext = os.path.splitext(name)[1].lower()
        artifact_type = (getattr(artifact, "artifact_type", None) or "")
        artifact_type = getattr(artifact_type, "value", artifact_type)
        content = artifact.content_text or ""

        # File extension / type mismatch heuristic.
        if ext in {".jpg", ".jpeg", ".png", ".gif"} and "image" not in str(artifact_type).lower():
            results.append(("extension_type_mismatch", f"{name} has an image extension but artifact type is {artifact_type}.", 0.6))
        if ext in {".exe", ".dll", ".bat", ".ps1"}:
            results.append(("executable_artifact", f"{name} is an executable or script.", 0.4))

        # Empty or zero-size artifact.
        if (artifact.source_size or 0) == 0:
            results.append(("zero_size", f"{name} has a recorded size of 0 bytes.", 0.5))

        # Timestamp inconsistency.
        created = artifact.created_time
        modified = artifact.modified_time
        if created is not None and modified is not None and modified < created:
            results.append(("timestamp_inversion", f"{name} has a modification time earlier than its creation time.", 0.7))

        # High-entropy content (possible compressed/encrypted data).
        if len(content) >= 256:
            entropy = self._shannon_entropy(content[:4096])
            if entropy >= 7.5:
                results.append(("high_entropy", f"{name} content entropy is {entropy:.2f}, suggesting compressed or encrypted data.", 0.5))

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