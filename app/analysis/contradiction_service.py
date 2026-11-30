"""Evidence-backed candidate contradiction detection."""
from __future__ import annotations

import json
from itertools import combinations, islice

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.analysis.models import ContradictionObservation
from app.artifacts.models import Artifact, Entity, EntityType

# Bounds keep candidate generation incremental and prevent a shared hub value
# from producing an unbounded cross-product.
MAX_ARTIFACTS = 1000
MAX_GROUP_PAIRS = 500
MAX_CANDIDATES = 2000


class ContradictionService:
    def __init__(self, session: Session):
        self.session = session

    def detect(self, case_id: int, affected_artifact_ids: set[int] | None = None) -> int:
        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id).limit(MAX_ARTIFACTS)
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
                # Normalized grouping makes Alice/alice comparable without
                # changing the original value stored on the entity.
                key = (entity.normalized_value or entity.value or "").casefold()
                if key:
                    value_to_artifacts.setdefault(key, set()).add(artifact.id)

        # Bounded, paginated-style candidate generation: only a capped slice of
        # pairs is processed per run so a hub value cannot flood the detector.
        candidate_pairs: set[tuple[int, int]] = set()
        for ids in value_to_artifacts.values():
            ordered = sorted(ids)
            candidate_pairs.update(islice(combinations(ordered, 2), MAX_GROUP_PAIRS))
            if len(candidate_pairs) >= MAX_CANDIDATES:
                break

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
            def normalized(entity: Entity) -> str:
                return (entity.normalized_value or entity.value or "").casefold()

            shared_values = {normalized(e) for e in left_entities} & {normalized(e) for e in right_entities}
            shared_values.discard("")
            if not shared_values:
                # No comparable context: different subjects must not be compared.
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
                left_norm = {value.casefold() for value in left_vals}
                right_norm = {value.casefold() for value in right_vals}
                if left_norm and right_norm and left_norm != right_norm and left_norm.isdisjoint(right_norm):
                    subject = sorted(shared_values)[0]
                    import hashlib
                    key_payload = json.dumps([
                        subject, entity_type.value, sorted(left_norm), sorted(right_norm),
                        left.artifact_id or left.source_path, right.artifact_id or right.source_path,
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

    def review_observation(self, observation_id: int, status: str) -> bool:
        """Record an investigator decision without deleting the observation.

        Only the four known states are accepted; any other value is rejected so
        a typo cannot silently discard a lead. Transaction ownership stays with
        the caller.
        """
        if status not in {"pending", "confirmed", "rejected", "superseded"}:
            raise ValueError(f"Invalid contradiction review status: {status}")
        observation = self.session.get(ContradictionObservation, observation_id)
        if observation is None:
            return False
        observation.review_status = status
        self.session.flush()
        return True