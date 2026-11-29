"""Side-by-side artifact comparison with source references."""
from __future__ import annotations

import difflib
from typing import Any

from sqlalchemy.orm import Session

from app.artifacts.models import Artifact
from app.evidence.models import Evidence


class ArtifactComparisonService:
    def __init__(self, session: Session):
        self.session = session

    def compare(self, case_id: int, left_pk: int, right_pk: int) -> dict[str, Any]:
        left = self.session.get(Artifact, left_pk)
        right = self.session.get(Artifact, right_pk)
        if left is None or right is None or left.case_id != case_id or right.case_id != case_id:
            raise ValueError("Both artifacts must belong to the case")
        left_evidence = self.session.get(Evidence, left.evidence_id)
        right_evidence = self.session.get(Evidence, right.evidence_id)
        if (left_evidence is None or left_evidence.case_id != case_id or left_evidence.removed_at is not None
                or right_evidence is None or right_evidence.case_id != case_id or right_evidence.removed_at is not None):
            raise ValueError("Both artifacts must belong to active evidence in the case")

        left_text = left.content_text or ""
        right_text = right.content_text or ""
        diff = list(difflib.unified_diff(
            left_text.splitlines(), right_text.splitlines(),
            fromfile=left.name or str(left.artifact_id),
            tofile=right.name or str(right.artifact_id),
            lineterm="",
        ))
        metadata_diff = {}
        for field in ("name", "source_path", "source_size", "content_hash", "created_time", "modified_time", "accessed_time"):
            lv = getattr(left, field, None)
            rv = getattr(right, field, None)
            if lv != rv:
                metadata_diff[field] = {"left": str(lv) if lv is not None else None, "right": str(rv) if rv is not None else None}

        return {
            "left": {"id": left.id, "artifact_id": left.artifact_id, "name": left.name},
            "right": {"id": right.id, "artifact_id": right.artifact_id, "name": right.name},
            "text_diff": diff[:500],
            "metadata_diff": metadata_diff,
            "identifiers": {
                "left_hash": left.content_hash,
                "right_hash": right.content_hash,
                "same_content": bool(left.content_hash and left.content_hash == right.content_hash),
            },
        }