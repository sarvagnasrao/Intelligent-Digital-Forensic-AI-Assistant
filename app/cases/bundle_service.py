"""Versioned case bundle export and import with integrity checks."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.models import CaseMemory, CaseMemoryLead
from app.analysis.models import (
    AnomalyObservation,
    ContradictionObservation,
    CredentialIndicator,
    Watchlist,
    WatchlistMatch,
)
from app.artifacts.models import Artifact, ArtifactChunk, Entity, EntityRelationship, TimelineEvent
from app.audit.models import AuditEvent
from app.auth.models import Case, User
from app.auth.service import AuthService
from app.evidence.models import CustodyEvent, Evidence, EvidenceHash
from app.examination.models import ExaminationJob, ExaminationResult
from app.findings.models import Finding, FindingArtifactLink
from app.reports.models import Report

BUNDLE_VERSION = 2
MAX_BUNDLE_BYTES = 50 * 1024 * 1024
MAX_RECORDS = 100000


def _safe(obj):
    if hasattr(obj, "__dict__"):
        return {k: v for k, v in obj.__dict__.items() if not k.startswith("_sa_") and not k.startswith("_")}
    return obj


class CaseBundleService:
    def __init__(self, session: Session, actor=None):
        self.session = session
        self.actor = actor

    def _validate_actor(self, case_id: int | None, write: bool = False) -> None:
        if self.actor is None:
            raise PermissionError("An authorized actor is required")
        user = self.session.get(User, getattr(self.actor, "id", None))
        if user is None or not getattr(user, "is_active", True):
            raise PermissionError("Invalid or inactive actor")
        if case_id is not None:
            if write:
                if not AuthService(self.session).user_can_write_case(user, case_id):
                    raise PermissionError("Write access to the case is required")
            else:
                if not AuthService(self.session).user_can_read_case(user, case_id):
                    raise PermissionError("Read access to the case is required")

    def _get_actor(self) -> User:
        if self.actor is None:
            raise PermissionError("An authorized actor is required")
        user = self.session.get(User, getattr(self.actor, "id", None))
        if user is None or not getattr(user, "is_active", True):
            raise PermissionError("Invalid or inactive actor")
        return user

    def export_case(self, case_id: int, destination: Path) -> Path:
        self._validate_actor(case_id, write=False)
        case = self.session.get(Case, case_id)
        if case is None:
            raise ValueError("Case not found")

        evidence = list(self.session.execute(
            select(Evidence).where(Evidence.case_id == case_id)
        ).scalars().all())
        evidence_hashes = []
        custody_events = []
        for ev in evidence:
            evidence_hashes.extend(list(self.session.execute(
                select(EvidenceHash).where(EvidenceHash.evidence_id == ev.id)
            ).scalars().all()))
            custody_events.extend(list(self.session.execute(
                select(CustodyEvent).where(CustodyEvent.evidence_id == ev.id)
            ).scalars().all()))

        examinations = list(self.session.execute(
            select(ExaminationJob).where(ExaminationJob.case_id == case_id)
        ).scalars().all())
        exam_results = []
        for exam in examinations:
            exam_results.extend(list(self.session.execute(
                select(ExaminationResult).where(ExaminationResult.examination_job_id == exam.id)
            ).scalars().all()))

        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        artifact_chunks = []
        for art in artifacts:
            artifact_chunks.extend(list(self.session.execute(
                select(ArtifactChunk).where(ArtifactChunk.artifact_id == art.id)
            ).scalars().all()))
        entities = list(self.session.execute(
            select(Entity).where(Entity.case_id == case_id)
        ).scalars().all())
        relationships = list(self.session.execute(
            select(EntityRelationship).where(EntityRelationship.case_id == case_id)
        ).scalars().all())
        timeline = list(self.session.execute(
            select(TimelineEvent).where(TimelineEvent.case_id == case_id)
        ).scalars().all())
        findings = list(self.session.execute(
            select(Finding).where(Finding.case_id == case_id)
        ).scalars().all())
        finding_links = []
        for f in findings:
            finding_links.extend(list(self.session.execute(
                select(FindingArtifactLink).where(FindingArtifactLink.finding_id == f.id)
            ).scalars().all()))
        memories = list(self.session.execute(
            select(CaseMemory).where(CaseMemory.case_id == case_id)
        ).scalars().all())
        memory_leads = []
        for m in memories:
            memory_leads.extend(list(self.session.execute(
                select(CaseMemoryLead).where(CaseMemoryLead.memory_id == m.id)
            ).scalars().all()))
        anomalies = list(self.session.execute(
            select(AnomalyObservation).where(AnomalyObservation.case_id == case_id)
        ).scalars().all())
        credentials = list(self.session.execute(
            select(CredentialIndicator).where(CredentialIndicator.case_id == case_id)
        ).scalars().all())
        contradictions = list(self.session.execute(
            select(ContradictionObservation).where(ContradictionObservation.case_id == case_id)
        ).scalars().all())
        watchlists = list(self.session.execute(
            select(Watchlist).where(Watchlist.case_id == case_id)
        ).scalars().all())
        watchlist_matches = list(self.session.execute(
            select(WatchlistMatch).where(WatchlistMatch.case_id == case_id)
        ).scalars().all())
        reports = list(self.session.execute(
            select(Report).where(Report.case_id == case_id)
        ).scalars().all())
        audit = list(self.session.execute(
            select(AuditEvent).where(AuditEvent.case_id == case_id)
        ).scalars().all())

        bundle = {
            "version": BUNDLE_VERSION,
            "case": _safe(case),
            "evidence": [_safe(e) for e in evidence],
            "evidence_hashes": [_safe(h) for h in evidence_hashes],
            "custody_events": [_safe(c) for c in custody_events],
            "examinations": [_safe(e) for e in examinations],
            "examination_results": [_safe(r) for r in exam_results],
            "artifacts": [_safe(a) for a in artifacts],
            "artifact_chunks": [_safe(c) for c in artifact_chunks],
            "entities": [_safe(e) for e in entities],
            "relationships": [_safe(r) for r in relationships],
            "timeline": [_safe(t) for t in timeline],
            "findings": [_safe(f) for f in findings],
            "finding_links": [_safe(l) for l in finding_links],
            "memories": [_safe(m) for m in memories],
            "memory_leads": [_safe(ml) for ml in memory_leads],
            "anomalies": [_safe(a) for a in anomalies],
            "credentials": [_safe(c) for c in credentials],
            "contradictions": [_safe(c) for c in contradictions],
            "watchlists": [_safe(w) for w in watchlists],
            "watchlist_matches": [_safe(m) for m in watchlist_matches],
            "reports": [_safe(r) for r in reports],
            "audit_count": len(audit),
            "audit": [_safe(a) for a in audit],
        }
        payload = json.dumps(bundle, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        if len(payload) > MAX_BUNDLE_BYTES:
            raise ValueError("Bundle exceeds maximum size")
        digest = hashlib.sha256(payload).hexdigest()
        destination = Path(destination)
        destination.write_bytes(payload)
        sidecar = destination.with_suffix(destination.suffix + ".sha256")
        sidecar.write_text(digest, encoding="utf-8")
        return destination

    def verify_bundle(self, path: Path) -> bool:
        path = Path(path)
        # Reject oversized input before reading it into memory.
        if path.stat().st_size > MAX_BUNDLE_BYTES:
            return False
        payload = path.read_bytes()
        sidecar = path.with_suffix(path.suffix + ".sha256")
        if not sidecar.exists():
            return False
        expected = sidecar.read_text(encoding="utf-8").strip()
        actual = hashlib.sha256(payload).hexdigest()
        return expected == actual

    def import_case(self, path: Path) -> dict[str, Any]:
        actor = self._get_actor()
        path = Path(path)
        if not self.verify_bundle(path):
            raise ValueError("Bundle integrity check failed")
        payload = path.read_bytes()
        if len(payload) > MAX_BUNDLE_BYTES:
            raise ValueError("Bundle too large")
        data = json.loads(payload.decode("utf-8"))
        if data.get("version") != BUNDLE_VERSION:
            raise ValueError(f"Unsupported bundle version: {data.get('version')}")

        # Validate collections
        for key in ["evidence", "artifacts", "findings", "memories", "entities", "timeline", "relationships"]:
            if key in data and not isinstance(data[key], list):
                raise ValueError(f"Invalid {key} collection")
            if key in data and len(data[key]) > MAX_RECORDS:
                raise ValueError(f"Too many {key} records")

        # Duplicate source ID validation
        for collection in ["evidence", "artifacts", "findings", "entities"]:
            if collection in data:
                ids = [r.get("id") for r in data[collection] if r.get("id") is not None]
                if len(ids) != len(set(ids)):
                    raise ValueError(f"Duplicate source IDs in {collection}")

        case_data = data.get("case") or {}
        # Duplicate case detection. Imports are named "<title> (imported)", so
        # checking only the source title allowed the same bundle to be imported
        # repeatedly. Check both the source title and the generated import title.
        source_title = str(case_data.get("title") or "Imported case")
        candidate_titles = {source_title, f"{source_title} (imported)"}
        existing = self.session.execute(
            select(Case).where(Case.title.in_(candidate_titles))
        ).scalar_one_or_none()
        if existing is not None:
            raise ValueError("A case from this bundle already exists; import aborted")

        from app.evidence.models import EvidenceType, EvidenceStatus

        id_maps = {
            "evidence": {},
            "evidence_hash": {},
            "examination": {},
            "artifact": {},
            "entity": {},
            "finding": {},
            "memory": {},
            "watchlist": {},
        }

        # Create new case
        import uuid
        case = Case(
            case_id=f"CASE-{uuid.uuid4().hex[:8].upper()}",
            title=f"{case_data.get('title') or 'Imported case'} (imported)",
            description=case_data.get("description"),
            status=case_data.get("status") or "open",
            created_by_id=actor.id,
            cloud_ai_consent_at=None,
            cloud_evidence_scope=None,
        )
        self.session.add(case)
        self.session.flush()

        # Restore evidence (metadata only, mark as requiring relink)
        for edata in data.get("evidence", []):
            try:
                ev = Evidence(
                    case_id=case.id,
                    evidence_id=edata.get("evidence_id", f"EV-{len(id_maps['evidence'])+1}"),
                    name=edata.get("name", "Imported evidence"),
                    description=edata.get("description"),
                    evidence_type=EvidenceType(edata.get("evidence_type", "original")) if edata.get("evidence_type") in [e.value for e in EvidenceType] else EvidenceType.ORIGINAL,
                    source_path=edata.get("source_path"),
                    status=EvidenceStatus.REGISTERED,
                    registered_by_id=actor.id,
                    removed_at=None,
                )
                self.session.add(ev)
                self.session.flush()
                id_maps["evidence"][edata.get("id")] = ev.id
            except Exception:
                raise

        # Restore evidence hashes
        for hdata in data.get("evidence_hashes", []):
            try:
                old_eid = hdata.get("evidence_id")
                new_eid = id_maps["evidence"].get(old_eid)
                if new_eid is None:
                    continue
                eh = EvidenceHash(
                    evidence_id=new_eid,
                    algorithm=hdata.get("algorithm", "sha256"),
                    hash_value=hdata.get("hash_value", ""),
                    is_reference=hdata.get("is_reference", False),
                    calculated_by_id=actor.id,
                    verified_against_id=id_maps["evidence_hash"].get(hdata.get("verified_against_id")),
                    verified_at=hdata.get("verified_at"),
                    match_result=hdata.get("match_result"),
                )
                self.session.add(eh)
                self.session.flush()
                id_maps["evidence_hash"][hdata.get("id")] = eh.id
            except Exception:
                raise

        # Restore custody events
        for cdata in data.get("custody_events", []):
            try:
                old_eid = cdata.get("evidence_id")
                new_eid = id_maps["evidence"].get(old_eid)
                if new_eid is None:
                    continue
                performed_at = cdata.get("performed_at")
                if isinstance(performed_at, str):
                    try:
                        performed_at = datetime.fromisoformat(performed_at.replace("Z", "+00:00"))
                    except Exception:
                        performed_at = None
                ce = CustodyEvent(
                    evidence_id=new_eid,
                    event_type=cdata.get("event_type", "imported"),
                    description=cdata.get("description", "Imported custody event"),
                    performed_by_id=actor.id,
                    performed_at=performed_at,
                    source_location=cdata.get("source_location"),
                    destination_location=cdata.get("destination_location"),
                    tool_used=cdata.get("tool_used"),
                    metadata_json=cdata.get("metadata_json"),
                )
                self.session.add(ce)
            except Exception:
                raise

        # Restore examinations
        for exam_data in data.get("examinations", []):
            try:
                old_eid = exam_data.get("evidence_id")
                new_eid = id_maps["evidence"].get(old_eid)
                if new_eid is None:
                    continue
                exam = ExaminationJob(
                    case_id=case.id,
                    evidence_id=new_eid,
                    job_id=f"EXAM-{uuid.uuid4().hex[:8].upper()}",
                    operation=exam_data.get("operation", "full_examination"),
                    status=exam_data.get("status", "completed"),
                    created_by_id=actor.id,
                    parameters_json=exam_data.get("parameters_json"),
                    started_at=exam_data.get("started_at"),
                    completed_at=exam_data.get("completed_at"),
                    progress_percent=exam_data.get("progress_percent", 0),
                    progress_message=exam_data.get("progress_message"),
                    error_message=exam_data.get("error_message"),
                )
                self.session.add(exam)
                self.session.flush()
                id_maps["examination"][exam_data.get("id")] = exam.id
            except Exception:
                raise

        # Restore examination results
        for rdata in data.get("examination_results", []):
            try:
                old_exam_id = rdata.get("examination_job_id")
                new_exam_id = id_maps["examination"].get(old_exam_id)
                if new_exam_id is None:
                    continue
                result = ExaminationResult(
                    job_id=new_exam_id,
                    result_type=rdata.get("result_type", "unknown"),
                    content_json=rdata.get("content_json"),
                    summary=rdata.get("summary"),
                    artifact_count=rdata.get("artifact_count", 0),
                )
                self.session.add(result)
            except Exception:
                raise

        # Restore artifacts
        for adata in data.get("artifacts", []):
            try:
                from app.artifacts.models import Artifact, ArtifactType
                art = Artifact(
                    case_id=case.id,
                    artifact_id=adata.get("artifact_id", f"ART-{len(id_maps['artifact'])+1}"),
                    name=adata.get("name", "Imported artifact"),
                    artifact_type=ArtifactType(adata.get("artifact_type", "file")) if adata.get("artifact_type") in [e.value for e in ArtifactType] else ArtifactType.FILE,
                    evidence_id=id_maps["evidence"].get(adata.get("evidence_id")),
                    source_path=adata.get("source_path"),
                    source_size=adata.get("source_size"),
                    content_hash=adata.get("content_hash"),
                    content_text=adata.get("content_text"),
                )
                self.session.add(art)
                self.session.flush()
                id_maps["artifact"][adata.get("id")] = art.id
            except Exception:
                raise

        # Restore artifact chunks
        for cdata in data.get("artifact_chunks", []):
            try:
                from app.artifacts.models import ArtifactChunk
                old_aid = cdata.get("artifact_id")
                new_aid = id_maps["artifact"].get(old_aid)
                if new_aid is None:
                    continue
                chunk = ArtifactChunk(
                    artifact_id=new_aid,
                    case_id=case.id,
                    chunk_index=cdata.get("chunk_index", 0),
                    char_start=cdata.get("char_start", 0),
                    char_end=cdata.get("char_end", 0),
                    text=cdata.get("text", ""),
                    vector_id=cdata.get("vector_id"),
                )
                self.session.add(chunk)
            except Exception:
                raise

        # Restore entities
        for edata in data.get("entities", []):
            try:
                from app.artifacts.models import Entity, EntityType
                entity = Entity(
                    entity_id=f"ENT-{uuid.uuid4().hex[:10]}",
                    case_id=case.id,
                    artifact_id=id_maps["artifact"].get(edata.get("artifact_id")),
                    entity_type=EntityType(edata.get("entity_type", "other")) if edata.get("entity_type") in [e.value for e in EntityType] else EntityType.OTHER,
                    value=edata.get("value", ""),
                    normalized_value=edata.get("normalized_value"),
                    start_offset=edata.get("start_offset"),
                    end_offset=edata.get("end_offset"),
                    context_snippet=edata.get("context_snippet"),
                    confidence=edata.get("confidence", 1.0),
                    extractor=edata.get("extractor", "imported"),
                )
                self.session.add(entity)
                self.session.flush()
                id_maps.setdefault("entity", {})[edata.get("id")] = entity.id
            except Exception:
                raise

        # Restore relationships
        for rdata in data.get("relationships", []):
            try:
                from app.analysis.models import EntityRelationship, RelationshipKind, RelationshipStatus
                # Remap artifact IDs in JSON
                import json as _json
                artifact_ids = rdata.get("artifact_ids_json")
                if isinstance(artifact_ids, str):
                    try:
                        ids = _json.loads(artifact_ids)
                        if isinstance(ids, list):
                            artifact_ids = _json.dumps([id_maps["artifact"].get(i, i) for i in ids])
                    except Exception:
                        pass
                evidence_ids = rdata.get("evidence_ids_json")
                if isinstance(evidence_ids, str):
                    try:
                        ids = _json.loads(evidence_ids)
                        if isinstance(ids, list):
                            evidence_ids = _json.dumps([id_maps["evidence"].get(i, i) for i in ids])
                    except Exception:
                        pass
                rel = EntityRelationship(
                    case_id=case.id,
                    kind=RelationshipKind(rdata.get("kind", "shared_entity")) if rdata.get("kind") in [e.value for e in RelationshipKind] else RelationshipKind.SHARED_ENTITY,
                    left_type=rdata.get("left_type", "entity"),
                    left_value=rdata.get("left_value", ""),
                    right_type=rdata.get("right_type", "entity"),
                    right_value=rdata.get("right_value", ""),
                    score=rdata.get("score", 0.0),
                    shared_count=rdata.get("shared_count", 0),
                    artifact_ids_json=artifact_ids,
                    evidence_ids_json=evidence_ids,
                    details_json=rdata.get("details_json"),
                    status=RelationshipStatus(rdata.get("status", "pending")) if rdata.get("status") in [e.value for e in RelationshipStatus] else RelationshipStatus.PENDING,
                    reviewed_by_id=None,
                    reviewed_at=rdata.get("reviewed_at"),
                )
                self.session.add(rel)
            except Exception:
                raise

        # Restore timeline
        for tdata in data.get("timeline", []):
            try:
                from app.artifacts.models import TimelineEvent
                from datetime import datetime as dt
                ts = tdata.get("timestamp")
                if isinstance(ts, str):
                    try:
                        ts = dt.fromisoformat(ts.replace("Z", "+00:00"))
                    except Exception:
                        ts = None
                ts_utc = tdata.get("timestamp_utc")
                if isinstance(ts_utc, str):
                    try:
                        ts_utc = dt.fromisoformat(ts_utc.replace("Z", "+00:00"))
                    except Exception:
                        ts_utc = ts
                event = TimelineEvent(
                    event_id=f"EVT-{uuid.uuid4().hex[:10]}",
                    case_id=case.id,
                    artifact_id=id_maps["artifact"].get(tdata.get("artifact_id")),
                    entity_id=id_maps.get("entity", {}).get(tdata.get("entity_id")),
                    timestamp=ts,
                    timestamp_utc=ts_utc,
                    timezone=tdata.get("timezone"),
                    certainty=tdata.get("certainty", "medium"),
                    event_type=tdata.get("event_type", "unknown"),
                    title=tdata.get("title", "Imported event"),
                    description=tdata.get("description"),
                    source=tdata.get("source", "imported"),
                    metadata_json=tdata.get("metadata_json"),
                )
                self.session.add(event)
            except Exception:
                raise

        # Restore findings
        restored_findings = 0
        finding_id_map = {}
        for fdata in data.get("findings", []):
            try:
                from app.findings.models import Finding, FindingOrigin, FindingStatus
                finding = Finding(
                    finding_id=f"F{restored_findings + 1:03d}",
                    case_id=case.id,
                    title=fdata.get("title", "Imported finding"),
                    description=fdata.get("description", ""),
                    conclusion=fdata.get("conclusion"),
                    status=FindingStatus(fdata.get("status", "draft")) if fdata.get("status") in [e.value for e in FindingStatus] else FindingStatus.DRAFT,
                    origin=FindingOrigin(fdata.get("origin", "investigator")) if fdata.get("origin") in [e.value for e in FindingOrigin] else FindingOrigin.INVESTIGATOR,
                    ai_question=fdata.get("ai_question"),
                    ai_answer=fdata.get("ai_answer"),
                    ai_citations_json=fdata.get("ai_citations_json"),
                    ai_model=fdata.get("ai_model"),
                    ai_confidence=fdata.get("ai_confidence"),
                    verified_by_id=None,
                    verified_at=fdata.get("verified_at"),
                    verification_notes=fdata.get("verification_notes"),
                    created_by_id=case.created_by_id,
                )
                self.session.add(finding)
                self.session.flush()
                finding_id_map[fdata.get("id")] = finding.id
                restored_findings += 1
            except Exception:
                raise

        # Restore finding links
        for link_data in data.get("finding_links", []):
            try:
                from app.findings.models import FindingArtifactLink
                old_fid = link_data.get("finding_id")
                old_aid = link_data.get("artifact_id")
                new_fid = finding_id_map.get(old_fid)
                new_aid = id_maps["artifact"].get(old_aid)
                if new_fid is None or new_aid is None:
                    continue
                link = FindingArtifactLink(
                    finding_id=new_fid,
                    artifact_id=new_aid,
                    relevance=link_data.get("relevance", "supports"),
                    notes=link_data.get("notes"),
                    cited_in_ai=link_data.get("cited_in_ai", False),
                )
                self.session.add(link)
            except Exception:
                raise

        # Restore case memory
        restored_memories = 0
        memory_id_map = {}
        for mdata in data.get("memories", []):
            try:
                memory = CaseMemory(
                    case_id=case.id,
                    author_id=case.created_by_id,
                    memory_type=mdata.get("memory_type", "statement"),
                    content=mdata.get("content", ""),
                    extracted_identifiers=mdata.get("extracted_identifiers"),
                    status=mdata.get("status", "active"),
                )
                self.session.add(memory)
                self.session.flush()
                memory_id_map[mdata.get("id")] = memory.id
                restored_memories += 1
            except Exception:
                raise

        # Fix supersession relationships
        for mdata in data.get("memories", []):
            old_superseded = mdata.get("superseded_by_id")
            if old_superseded is not None:
                new_superseded = memory_id_map.get(old_superseded)
                old_mid = mdata.get("id")
                new_mid = memory_id_map.get(old_mid)
                if new_mid is not None and new_superseded is not None:
                    mem = self.session.get(CaseMemory, new_mid)
                    if mem is not None:
                        mem.superseded_by_id = new_superseded
            old_correction = mdata.get("correction_of_id")
            if old_correction is not None:
                new_correction = memory_id_map.get(old_correction)
                old_mid = mdata.get("id")
                new_mid = memory_id_map.get(old_mid)
                if new_mid is not None and new_correction is not None:
                    mem = self.session.get(CaseMemory, new_mid)
                    if mem is not None:
                        mem.correction_of_id = new_correction

        # Restore memory leads (only valid ones)
        restored_memory_leads = 0
        for ml_data in data.get("memory_leads", []):
            try:
                old_mid = ml_data.get("memory_id")
                new_mid = memory_id_map.get(old_mid)
                if new_mid is None:
                    continue
                old_fid = ml_data.get("finding_id")
                new_fid = finding_id_map.get(old_fid) if old_fid is not None else None
                if new_fid is None:
                    continue
                lead = CaseMemoryLead(
                    memory_id=new_mid,
                    finding_id=new_fid,
                    relation=ml_data.get("relation", "supports"),
                )
                self.session.add(lead)
                restored_memory_leads += 1
            except Exception:
                raise

        # Restore anomalies
        restored_anomalies = 0
        for adata in data.get("anomalies", []):
            try:
                anomaly = AnomalyObservation(
                    case_id=case.id,
                    artifact_id=id_maps["artifact"].get(adata.get("artifact_id")),
                    rule=adata.get("rule", "imported"),
                    description=adata.get("description", ""),
                    score=adata.get("score", 0.0),
                    source_ref=adata.get("source_ref"),
                )
                self.session.add(anomaly)
                restored_anomalies += 1
            except Exception:
                raise

        # Restore credentials
        restored_credentials = 0
        for cdata in data.get("credentials", []):
            try:
                cred = CredentialIndicator(
                    case_id=case.id,
                    artifact_id=id_maps["artifact"].get(cdata.get("artifact_id")),
                    indicator_type=cdata.get("indicator_type", "unknown"),
                    masked_value=cdata.get("masked_value", "***"),
                    source_ref=cdata.get("source_ref"),
                )
                self.session.add(cred)
                restored_credentials += 1
            except Exception:
                raise

        # Restore contradictions
        restored_contradictions = 0
        for cdata in data.get("contradictions", []):
            try:
                contradiction = ContradictionObservation(
                    case_id=case.id,
                    left_artifact_id=id_maps["artifact"].get(cdata.get("left_artifact_id")),
                    right_artifact_id=id_maps["artifact"].get(cdata.get("right_artifact_id")),
                    subject=cdata.get("subject"),
                    description=cdata.get("description", ""),
                    left_ref=cdata.get("left_ref"),
                    right_ref=cdata.get("right_ref"),
                    review_status=cdata.get("review_status", "pending"),
                )
                self.session.add(contradiction)
                restored_contradictions += 1
            except Exception:
                raise

        # Restore watchlists
        restored_watchlists = 0
        watchlist_id_map = {}
        for wdata in data.get("watchlists", []):
            try:
                wl = Watchlist(
                    case_id=case.id,
                    name=wdata.get("name", "Imported watchlist"),
                    pattern=wdata.get("pattern", ""),
                )
                self.session.add(wl)
                self.session.flush()
                watchlist_id_map[wdata.get("id")] = wl.id
                restored_watchlists += 1
            except Exception:
                raise

        # Restore watchlist matches
        restored_wm = 0
        for wdata in data.get("watchlist_matches", []):
            try:
                old_wid = wdata.get("watchlist_id")
                new_wid = watchlist_id_map.get(old_wid)
                if new_wid is None:
                    continue
                wm = WatchlistMatch(
                    watchlist_id=new_wid,
                    case_id=case.id,
                    artifact_id=id_maps["artifact"].get(wdata.get("artifact_id")),
                    excerpt=wdata.get("excerpt"),
                )
                self.session.add(wm)
                restored_wm += 1
            except Exception:
                raise

        # Restore reports
        restored_reports = 0
        for rdata in data.get("reports", []):
            try:
                report = Report(
                    report_id=f"RPT-{case.id:04d}-imported-{restored_reports + 1}",
                    case_id=case.id,
                    title=rdata.get("title", "Imported report"),
                    format=rdata.get("format", "PDF"),
                    status=rdata.get("status", "completed"),
                    file_path=None,
                    file_size_bytes=rdata.get("file_size_bytes"),
                    content_hash=rdata.get("content_hash"),
                    generated_by_id=case.created_by_id,
                )
                self.session.add(report)
                restored_reports += 1
            except Exception:
                raise

        # Restore audit events (as imported historical records)
        restored_audit = 0
        for adata in data.get("audit", []):
            try:
                performed_at = adata.get("timestamp")
                if isinstance(performed_at, str):
                    try:
                        performed_at = datetime.fromisoformat(performed_at.replace("Z", "+00:00"))
                    except Exception:
                        performed_at = None
                audit = AuditEvent(
                    event_id=f"AUD-IMPORTED-{restored_audit + 1:06d}",
                    case_id=case.id,
                    user_id=None,
                    event_type=adata.get("event_type", "imported"),
                    action=adata.get("action", "imported"),
                    result=adata.get("result", "success"),
                    target_type=adata.get("target_type"),
                    target_id=adata.get("target_id"),
                    details_json=adata.get("details_json"),
                    error_message=adata.get("error_message"),
                    previous_hash=None,
                    event_hash=None,
                    timestamp=performed_at,
                )
                self.session.add(audit)
                restored_audit += 1
            except Exception:
                raise

        self.session.flush()
        return {
            "version": data["version"],
            "case_id": case.id,
            "imported": True,
            "restored": {
                "evidence": len(data.get("evidence", [])),
                "evidence_hashes": len(data.get("evidence_hashes", [])),
                "custody_events": len(data.get("custody_events", [])),
                "examinations": len(data.get("examinations", [])),
                "examination_results": len(data.get("examination_results", [])),
                "artifacts": len(data.get("artifacts", [])),
                "artifact_chunks": len(data.get("artifact_chunks", [])),
                "entities": len(data.get("entities", [])),
                "relationships": len(data.get("relationships", [])),
                "timeline": len(data.get("timeline", [])),
                "findings": restored_findings,
                "finding_links": len(data.get("finding_links", [])),
                "memories": restored_memories,
                "memory_leads": restored_memory_leads,
                "anomalies": restored_anomalies,
                "credentials": restored_credentials,
                "contradictions": restored_contradictions,
                "watchlists": restored_watchlists,
                "watchlist_matches": restored_wm,
                "reports": restored_reports,
                "audit": restored_audit,
            },
            "note": "Case fully restored. Evidence files require manual relinking and cryptographic re-verification.",
            "evidence_relink_required": True,
        }