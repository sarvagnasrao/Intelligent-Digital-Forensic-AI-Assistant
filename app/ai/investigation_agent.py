"""Bounded, source-grounded investigation agent for the AI Analysis path.

This is not a separate chatbot. It is a controlled retrieval orchestrator that
uses the existing search, graph, timeline, memory and findings services under a
case-scoped, read-only tool registry. Every returned item keeps its original
artifact citation so the worker prompt can ground the answer.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from app.config import get_config


@dataclass
class AgentBounds:
    max_steps: int = 6
    max_tool_calls: int = 24
    max_artifacts: int = 12
    graph_depth: int = 1
    context_chars: int = 40000
    max_requests: int = 4
    timeout_seconds: float = 60.0


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


class InvestigationAgent:
    """Run a bounded, multi-step retrieval for one question."""

    def __init__(self, session, case_id: int, bounds: AgentBounds | None = None):
        self.session = session
        self.case_id = case_id
        self.bounds = bounds or AgentBounds()
        self.tool_calls = 0
        self.started = time.monotonic()
        self.seen_artifact_ids: set[int] = set()

    def _budget_ok(self) -> bool:
        if self.tool_calls >= self.bounds.max_tool_calls:
            return False
        if time.monotonic() - self.started > self.bounds.timeout_seconds:
            return False
        return True

    def _record_call(self) -> None:
        self.tool_calls += 1

    # ---- tools (read-only, case-scoped) ----
    def tool_case_metadata(self) -> dict[str, Any]:
        self._record_call()
        from app.cases.models import Case
        from sqlalchemy import select
        case = self.session.scalar(select(Case).where(Case.id == self.case_id))
        if case is None:
            return {"error": "case not found"}
        return {
            "case_id": case.id,
            "title": getattr(case, "title", None),
            "status": getattr(case, "status", None),
            "archived": getattr(case, "archived_at", None) is not None,
        }

    def tool_evidence_list(self) -> list[dict[str, Any]]:
        self._record_call()
        from app.evidence.models import Evidence
        from sqlalchemy import select
        rows = self.session.execute(
            select(Evidence).where(Evidence.case_id == self.case_id, Evidence.removed_at.is_(None))
        ).scalars().all()
        return [
            {"evidence_id": e.evidence_id, "name": getattr(e, "name", None), "status": getattr(e, "status", None)}
            for e in rows
        ]

    def tool_artifact_inspect(self, artifact_pk: int) -> dict[str, Any] | None:
        self._record_call()
        from app.artifacts.models import Artifact
        from app.evidence.models import Evidence
        artifact = self.session.get(Artifact, artifact_pk)
        if artifact is None or artifact.case_id != self.case_id:
            return None
        evidence = self.session.get(Evidence, artifact.evidence_id)
        if evidence is None or evidence.case_id != self.case_id or evidence.removed_at is not None:
            return None
        return {
            "artifact_pk": artifact.id,
            "artifact_id": artifact.artifact_id,
            "name": artifact.name,
            "source_path": artifact.source_path,
            "content_preview": (artifact.content_text or "")[:500],
            "entity_count": None,
        }

    def tool_exact_artifact_refs(self, refs: list[str]) -> list[int]:
        self._record_call()
        from sqlalchemy import func, select
        from app.artifacts.models import Artifact
        from app.evidence.models import Evidence
        if not refs:
            return []
        rows = self.session.execute(
            select(Artifact.id).join(Evidence, Artifact.evidence_id == Evidence.id).where(
                Artifact.case_id == self.case_id,
                Evidence.removed_at.is_(None),
                func.upper(Artifact.artifact_id).in_([r.upper() for r in refs]),
            )
        ).scalars().all()
        return [int(value) for value in rows]

    def tool_search_hybrid(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        self._record_call()
        import asyncio
        from app.artifacts.service import SearchService
        service = SearchService(self.session)
        loop = asyncio.new_event_loop()
        try:
            results = loop.run_until_complete(
                service.hybrid_search(self.case_id, query, keyword_limit=limit, semantic_limit=limit, allow_keyword_fallback=True)
            )
        finally:
            try:
                loop.run_until_complete(service.close())
            except Exception:
                pass
            loop.close()
        return results or []

    def tool_entities_for_artifact(self, artifact_pk: int) -> list[dict[str, Any]]:
        self._record_call()
        from sqlalchemy import select
        from app.artifacts.models import Entity
        rows = self.session.execute(
            select(Entity).where(Entity.artifact_id == artifact_pk, Entity.case_id == self.case_id)
        ).scalars().all()
        return [{"type": e.entity_type.value, "value": e.value} for e in rows]

    def tool_relationships(self, entity_value: str, limit: int = 25) -> list[dict[str, Any]]:
        self._record_call()
        from sqlalchemy import select
        from app.analysis.models import EntityRelationship
        rows = self.session.execute(
            select(EntityRelationship).where(
                EntityRelationship.case_id == self.case_id,
            )
        ).scalars().all()
        out = []
        for row in rows:
            if entity_value.lower() in (row.left_value or "").lower() or entity_value.lower() in (row.right_value or "").lower():
                out.append({
                    "kind": row.kind.value,
                    "left": f"{row.left_type}:{row.left_value}",
                    "right": f"{row.right_type}:{row.right_value}",
                    "score": row.score,
                    "status": row.status.value,
                })
            if len(out) >= limit:
                break
        return out

    def tool_timeline(self, limit: int = 50) -> list[dict[str, Any]]:
        self._record_call()
        from app.analysis.service import AnalysisService
        service = AnalysisService(self.session)
        events = service.list_timeline(self.case_id, limit=limit)
        return [{"event_type": e.event_type, "title": e.title, "timestamp": str(e.timestamp)} for e in events]

    def tool_memories(self, question: str, limit: int = 8) -> list[dict[str, Any]]:
        self._record_call()
        from app.analysis.case_memory_correlation import relevant_memories
        rows = relevant_memories(self.session, self.case_id, question, limit=limit)
        return [{"memory_type": m.memory_type, "content": m.content, "status": m.status} for m in rows]

    def tool_findings(self, limit: int = 25) -> list[dict[str, Any]]:
        self._record_call()
        from sqlalchemy import select
        from app.findings.models import Finding
        rows = self.session.execute(
            select(Finding).where(Finding.case_id == self.case_id).order_by(Finding.id.desc()).limit(limit)
        ).scalars().all()
        return [{"title": f.title, "status": f.status.value, "origin": f.origin.value} for f in rows]

    def tool_anomalies(self, limit: int = 50) -> list[dict[str, Any]]:
        self._record_call()
        from sqlalchemy import select
        from app.analysis.models import AnomalyObservation
        rows = self.session.execute(
            select(AnomalyObservation).where(AnomalyObservation.case_id == self.case_id).limit(limit)
        ).scalars().all()
        return [{"rule": r.rule, "description": r.description, "source_ref": r.source_ref} for r in rows]

    def tool_watchlist_matches(self, limit: int = 50) -> list[dict[str, Any]]:
        self._record_call()
        from sqlalchemy import select
        from app.analysis.models import WatchlistMatch
        rows = self.session.execute(
            select(WatchlistMatch).where(WatchlistMatch.case_id == self.case_id).limit(limit)
        ).scalars().all()
        return [{"watchlist_id": r.watchlist_id, "artifact_id": r.artifact_id, "excerpt": r.excerpt} for r in rows]

    def tool_credential_indicators(self, limit: int = 50) -> list[dict[str, Any]]:
        self._record_call()
        from sqlalchemy import select
        from app.analysis.models import CredentialIndicator
        rows = self.session.execute(
            select(CredentialIndicator).where(CredentialIndicator.case_id == self.case_id).limit(limit)
        ).scalars().all()
        return [{"type": r.indicator_type, "masked_value": r.masked_value, "source_ref": r.source_ref} for r in rows]

    def tool_contradictions(self, limit: int = 50) -> list[dict[str, Any]]:
        self._record_call()
        from sqlalchemy import select
        from app.analysis.models import ContradictionObservation
        rows = self.session.execute(
            select(ContradictionObservation).where(ContradictionObservation.case_id == self.case_id).limit(limit)
        ).scalars().all()
        return [{"subject": r.subject, "description": r.description, "left_ref": r.left_ref, "right_ref": r.right_ref, "status": r.review_status} for r in rows]

    def tool_compare_artifacts(self, left_pk: int, right_pk: int) -> dict[str, Any]:
        self._record_call()
        from app.artifacts.comparison_service import ArtifactComparisonService
        return ArtifactComparisonService(self.session).compare(self.case_id, left_pk, right_pk)

    # ---- orchestration ----
    def collect(self, question: str, *, expand_graph: bool = False, max_artifacts: int = 12) -> list[dict[str, Any]]:
        """Return a list of retrieved artifact items compatible with AskWorker.

        Uses bounded model-directed tool selection: starts with exact references
        and hybrid search, then conditionally expands based on results and
        question characteristics.
        """
        self.bounds.max_artifacts = max(1, min(max_artifacts, self.bounds.max_artifacts))
        items: list[dict[str, Any]] = []
        seen: set[int] = set()

        def add_artifact(artifact, score=None, chunk_index=None, source=None):
            if artifact is None or artifact.id in seen:
                return
            if len(items) >= self.bounds.max_artifacts:
                return
            # validate case + active evidence
            from app.evidence.models import Evidence
            evidence = self.session.get(Evidence, artifact.evidence_id)
            if evidence is None or evidence.case_id != self.case_id or evidence.removed_at is not None:
                return
            seen.add(artifact.id)
            self.seen_artifact_ids.add(artifact.id)
            items.append({"_artifact": artifact, "score": score, "chunk_index": chunk_index, "source": source})

        import re
        q_lower = question.lower()

        # Step 1: exact artifact references
        refs = list(dict.fromkeys(m.group().upper() for m in re.finditer(r"\b[A-Z]{2,}-\d+\b", question)))
        if refs and self._budget_ok():
            ids = self.tool_exact_artifact_refs(refs)
            from app.artifacts.models import Artifact
            for pk in ids:
                art = self.session.get(Artifact, pk)
                if art is not None:
                    add_artifact(art, score=None, source="exact artifact ID")

        # Step 2: hybrid search (always for investigation questions)
        if len(items) < self.bounds.max_artifacts and self._budget_ok():
            results = self.tool_search_hybrid(question, limit=20)
            from app.artifacts.models import Artifact
            for result in results:
                artifact = result.get("artifact")
                if artifact is None:
                    aid = result.get("artifact_id")
                    if aid is not None:
                        artifact = self.session.get(Artifact, aid)
                add_artifact(artifact, score=result.get("score"), chunk_index=result.get("chunk_index"), source=result.get("source"))
                if len(items) >= self.bounds.max_artifacts:
                    break

        # Step 3: graph expansion (when question mentions entities or expand_graph)
        entity_terms = any(term in q_lower for term in ["entity", "relationship", "connected", "linked", "associated"])
        if (expand_graph or entity_terms) and self._budget_ok() and items:
            from app.artifacts.models import Artifact, Entity
            from sqlalchemy import select
            seed_ids = [it["_artifact"].id for it in items[:5]]
            entity_rows = self.session.execute(
                select(Entity).where(Entity.artifact_id.in_(seed_ids), Entity.case_id == self.case_id)
            ).scalars().all()
            neighbor_values = {e.normalized_value or e.value for e in entity_rows if e.normalized_value or e.value}
            if neighbor_values:
                related_artifacts = self.session.execute(
                    select(Artifact).join(Entity, Entity.artifact_id == Artifact.id).where(
                        Artifact.case_id == self.case_id,
                        Entity.value.in_(list(neighbor_values)[:20]),
                    )
                ).scalars().all()
                for art in related_artifacts:
                    add_artifact(art, source="graph expansion")
                    if len(items) >= self.bounds.max_artifacts:
                        break

        # Step 4: memory retrieval (when question mentions notes or memory)
        memory_terms = any(term in q_lower for term in ["remember", "note", "memory", "said", "told"])
        if memory_terms and self._budget_ok():
            self.tool_memories(question, limit=5)

        # Step 5: anomaly/contradiction (when question mentions suspicious or conflict)
        anomaly_terms = any(term in q_lower for term in ["anomaly", "suspicious", "unusual", "contradiction", "conflict"])
        if anomaly_terms and self._budget_ok():
            self.tool_anomalies(limit=10)
            self.tool_contradictions(limit=10)

        return items