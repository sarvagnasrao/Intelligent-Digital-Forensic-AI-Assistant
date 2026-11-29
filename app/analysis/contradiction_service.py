"""Evidence-backed candidate contradiction detection."""
from __future__ import annotations

import json
from itertools import combinations

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.analysis.models import ContradictionObservation
from app.artifacts.models import Artifact, Entity, EntityType


class ContradictionService:
    def __init__(self, session: Session):
        self.session = session

    def detect(self, case_id: int, affected_artifact_ids: set[int] | None = None) -> int:
        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        if affected_artifact_ids:
            artifacts = [a for a in artifacts if a.id in affected_artifact_ids]
        entities_by_artifact = {}
        for artifact in artifacts:
            rows = list(self.session.execute(
                select(Entity).where(Entity.artifact_id == artifact.id, Entity.case_id == case_id)
            ).scalars().all())
            entities_by_artifact[artifact.id] = rows

        # Non-destructive: mark pending observations touching affected artifacts
        # as superseded rather than deleting them. Reviewed/confirmed/rejected
        # records are never altered.
        if affected_artifact_ids:
            from datetime import datetime, timezone
            pending = self.session.execute(
                select(ContradictionObservation).where(
                    ContradictionObservation.case_id == case_id,
                    ContradictionObservation.review_status == "pending",
                    or_(
                        ContradictionObservation.left_artifact_id.in_(affected_artifact_ids),
                        ContradictionObservation.right_artifact_id.in_(affected_artifact_ids),
                    ),
                )
            ).scalars().all()
            for observation in pending:
                details = observation.description or ""
                if "[superseded" not in details:
                    observation.description = details + f"\n[superseded by incremental analysis {datetime.now(timezone.utc).isoformat()}]"
        written = 0
        # Group artifacts by shared entity value to avoid quadratic scans.
        value_to_artifacts: dict[str, set[int]] = {}
        for artifact in artifacts:
            for entity in entities_by_artifact.get(artifact.id, []):
                value_to_artifacts.setdefault(entity.value, set()).add(artifact.id)

        # Candidate generation covers every pair in each shared-value group.
        # Because detection is scoped to affected artifacts, group size is
        # bounded by the changed evidence set rather than the whole case.
        candidate_pairs: set[tuple[int, int]] = set()
        for value, ids in value_to_artifacts.items():
            ids = sorted(ids)
            for i, left in enumerate(ids):
                for right in ids[i + 1:]:
                    candidate_pairs.add((left, right))

        artifact_map = {a.id: a for a in artifacts}
        for left_id, right_id in candidate_pairs:
            left = artifact_map.get(left_id)
            right = artifact_map.get(right_id)
            if left is None or right is None:
                continue
            left_entities = entities_by_artifact.get(left.id, [])
            right_entities = entities_by_artifact.get(right.id, [])
            if not left_entities or not right_entities:
                continue
            shared_values = {e.value for e in left_entities} & {e.value for e in right_entities}
            if not shared_values:
                continue
            left_by_type = {}
            for e in left_entities:
                left_by_type.setdefault(e.entity_type, []).append(e.value)
            right_by_type = {}
            for e in right_entities:
                right_by_type.setdefault(e.entity_type, []).append(e.value)
            for entity_type in (EntityType.EMAIL, EntityType.PHONE, EntityType.PERSON, EntityType.HASH):
                left_vals = set(left_by_type.get(entity_type, []))
                right_vals = set(right_by_type.get(entity_type, []))
                if left_vals and right_vals and left_vals != right_vals and left_vals.isdisjoint(right_vals):
                    subject = next(iter(shared_values))
                    import hashlib
                    key_payload = json.dumps([
                        subject, entity_type.value, sorted(left_vals), sorted(right_vals),
                    ], sort_keys=True, ensure_ascii=False)
                    candidate_key = hashlib.sha256(key_payload.encode("utf-8")).hexdigest()[:32]
                    existing = self.session.scalar(
                        select(ContradictionObservation).where(
                            ContradictionObservation.case_id == case_id,
                            ContradictionObservation.candidate_key == candidate_key,
                        )
                    )
                    if existing is not None:
                        continue
                    self.session.add(ContradictionObservation(
                        case_id=case_id,
                        left_artifact_id=left.id,
                        right_artifact_id=right.id,
                        subject=subject,
                        description=(
                            f"Potential conflict on {entity_type.value}: "
                            f"{left.name or left.artifact_id} reports {sorted(left_vals)}, "
                            f"while {right.name or right.artifact_id} reports {sorted(right_vals)}."
                        ),
                        left_ref=left.artifact_id or left.source_path,
                        right_ref=right.artifact_id or right.source_path,
                        review_status="pending",
                        candidate_key=candidate_key,
                    ))
                    written += 1
        self.session.flush()
        return written