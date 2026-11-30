"""Evidence-backed candidate contradiction detection.

A candidate is only raised when two artifacts share a comparable context (at
least one normalized entity value) but report disjoint values for the same
entity type. Different subjects, dates or unrelated artifacts are never
compared. The detector produces *candidates* for investigator review; it never
declares a factual contradiction.

Detection is non-destructive: confirmed/rejected rows are never changed,
pending rows affected by a re-scan are annotated as superseded, and candidate
identity is stable across runs so the same conflict is not recreated.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from itertools import combinations, islice

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.analysis.models import ContradictionObservation
from app.artifacts.models import Artifact, Entity, EntityType

# Bounds keep candidate generation incremental and prevent a shared hub value
# from producing an unbounded cross-product.
MAX_ARTIFACTS = 1000
MAX_GROUP_PAIRS = 500
MAX_CANDIDATES = 2000
SUPERSEDED_MARKER = "[superseded by incremental analysis"


def _normalized(entity: Entity) -> str:
    """Comparable form; the original entity value is never mutated."""
    return (entity.normalized_value or entity.value or "").casefold()


class ContradictionService:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def comparable_context(
        left_entities: list[Entity], right_entities: list[Entity],
    ) -> set[str]:
        """Normalized values shared by both artifacts.

        An empty set means there is no comparable context and the pair must
        not be scored -- this is what distinguishes a genuine conflict from
        two unrelated subjects that merely mention different values.
        """
        shared = {_normalized(e) for e in left_entities} & {_normalized(e) for e in right_entities}
        shared.discard("")
        return shared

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

        existing = list(self.session.execute(
            select(ContradictionObservation).where(ContradictionObservation.case_id == case_id)
        ).scalars().all())
        # Preload stable keys so candidate generation does not issue one query
        # per pair.
        existing_keys = {row.candidate_key for row in existing if row.candidate_key}

        # Non-destructive: mark pending observations touching affected artifacts
        # as superseded rather than deleting them. Reviewed rows are untouched.
        if affected_artifact_ids:
            for observation in existing:
                if observation.review_status != "pending":
                    continue
                if not (
                    observation.left_artifact_id in affected_artifact_ids
                    or observation.right_artifact_id in affected_artifact_ids
                ):
                    continue
                details = observation.description or ""
                if SUPERSEDED_MARKER not in details:
                    observation.description = (
                        details
                        + f"\n{SUPERSEDED_MARKER} {datetime.now(timezone.utc).isoformat()}]"
                    )

        # Group artifacts by shared normalized entity value to avoid quadratic
        # scans across the whole case.
        value_to_artifacts: dict[str, set[int]] = {}
        for artifact in artifacts:
            for entity in entities_by_artifact.get(artifact.id, []):
                key = _normalized(entity)
                if key:
                    value_to_artifacts.setdefault(key, set()).add(artifact.id)

        # Bounded, rotating-window candidate processing. The window advances
        # with the number of already-recorded candidates, so successive runs
        # cover different pairs instead of always re-scanning the same slice.
        # Hub values are capped per group and the total per run is capped too.
        cursor = len(existing)
        candidate_pairs: set[tuple[int, int]] = set()
        for group_key in sorted(value_to_artifacts):
            ordered = sorted(value_to_artifacts[group_key])
            pair_count = len(ordered) * (len(ordered) - 1) // 2
            if pair_count == 0:
                continue
            start = cursor % pair_count
            candidate_pairs.update(
                islice(combinations(ordered, 2), start, start + MAX_GROUP_PAIRS)
            )
            if len(candidate_pairs) >= MAX_CANDIDATES:
                break

        artifact_map = {a.id: a for a in artifacts}
        written = 0
        for left_id, right_id in sorted(candidate_pairs):
            left = artifact_map.get(left_id)
            right = artifact_map.get(right_id)
            if left is None or right is None:
                continue
            left_entities = entities_by_artifact.get(left.id, [])
            right_entities = entities_by_artifact.get(right.id, [])
            if not left_entities or not right_entities:
                continue
            shared_values = self.comparable_context(left_entities, right_entities)
            if not shared_values:
                # No comparable context: different subjects must not be compared.
                continue
            left_by_type: dict[EntityType, set[str]] = {}
            right_by_type: dict[EntityType, set[str]] = {}
            for e in left_entities:
                left_by_type.setdefault(e.entity_type, set()).add(e.value)
            for e in right_entities:
                right_by_type.setdefault(e.entity_type, set()).add(e.value)
            for entity_type in (EntityType.EMAIL, EntityType.PHONE, EntityType.PERSON, EntityType.HASH):
                left_norm = {v.casefold() for v in left_by_type.get(entity_type, set())}
                right_norm = {v.casefold() for v in right_by_type.get(entity_type, set())}
                if left_norm and right_norm and left_norm != right_norm and left_norm.isdisjoint(right_norm):
                    subject = sorted(shared_values)[0]
                    key_payload = json.dumps([
                        subject, entity_type.value, sorted(left_norm), sorted(right_norm),
                        left.artifact_id or left.source_path, right.artifact_id or right.source_path,
                    ], sort_keys=True, ensure_ascii=False)
                    candidate_key = hashlib.sha256(key_payload.encode("utf-8")).hexdigest()[:32]
                    if candidate_key in existing_keys:
                        continue
                    existing_keys.add(candidate_key)
                    self.session.add(ContradictionObservation(
                        case_id=case_id,
                        left_artifact_id=left.id,
                        right_artifact_id=right.id,
                        subject=subject,
                        description=(
                            f"Potential conflict on {entity_type.value}: "
                            f"{left.name or left.artifact_id} reports {sorted(left_norm)}, "
                            f"while {right.name or right.artifact_id} reports {sorted(right_norm)}."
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
        the caller. Reviewed rows are never re-scored by ``detect``.
        """
        if status not in {"pending", "confirmed", "rejected", "superseded"}:
            raise ValueError(f"Invalid contradiction review status: {status}")
        observation = self.session.get(ContradictionObservation, observation_id)
        if observation is None:
            return False
        observation.review_status = status
        self.session.flush()
        return True
