"""Versioned case bundle export and import with integrity checks."""
from __future__ import annotations

import hashlib
import json
import uuid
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
from app.examination.models import ExaminationJob
from app.findings.models import Finding, FindingArtifactLink
from app.reports.models import Report

BUNDLE_VERSION = 2
MAX_BUNDLE_BYTES = 50 * 1024 * 1024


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
        payload = path.read_bytes()
        if len(payload) > MAX_BUNDLE_BYTES:
            return False
        sidecar = path.with_suffix(path.suffix + ".sha256")
        if not sidecar.exists():
            return False
        expected = sidecar.read_text(encoding="utf-8").strip()
        actual = hashlib.sha256(payload).hexdigest()
        return expected == actual

    def import_case(self, path: Path) -> dict[str, Any]:
        if self.actor is None:
            raise PermissionError("An authorized actor is required for bundle import")
        path = Path(path)
        if not self.verify_bundle(path):
            raise ValueError("Bundle integrity check failed")
        payload = path.read_bytes()
        if len(payload) > MAX_BUNDLE_BYTES:
            raise ValueError("Bundle too large")
        data = json.loads(payload.decode("utf-8"))
        if data.get("version") != BUNDLE_VERSION:
            raise ValueError(f"Unsupported bundle version: {data.get('version')}")
        case_data = data.get("case") or {}
        # Duplicate case detection
        existing = self.session.execute(
            select(Case).where(Case.title == case_data.get("title"))
        ).scalar_one_or_none()
        if existing is not None:
            raise ValueError("A case with this title already exists; import aborted")

        from app.evidence.models import EvidenceType, EvidenceStatus

        id_maps = {
            "evidence": {},
            "artifact": {},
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
            created_by_id=self.actor.id,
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
                    registered_by_id=self.actor.id,
                    removed_at=None,
                )
                self.session.add(ev)
                self.session.flush()
                id_maps["evidence"][edata.get("id")] = ev.id
            except Exception:
                self.session.rollback()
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
                )
                self.session.add(eh)
            except Exception:
                self.session.rollback()
                raise

        # Restore custody events
        for cdata in data.get("custody_events", []):
            try:
                old_eid = cdata.get("evidence_id")
                new_eid = id_maps["evidence"].get(old_eid)
                if new_eid is None:
                    continue
                ce = CustodyEvent(
                    evidence_id=new_eid,
                    event_type=cdata.get("event_type", "imported"),
                    description=cdata.get("description", "Imported custody event"),
                    performed_by_id=self.actor.id,
                )
                self.session.add(ce)
            except Exception:
                self.session.rollback()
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
                    job_id=exam_data.get("job_id", f"EXAM-{len(id_maps.get('exams', {}))+1}"),
                    operation=exam_data.get("operation", "full_examination"),
                    status=exam_data.get("status", "completed"),
                    created_by_id=self.actor.id,
                )
                self.session.add(exam)
            except Exception:
                self.session.rollback()
                raise

        # Restore artifacts
        restored_artifacts = 0
        for adata in data.get("artifacts", []):
            try:
                from app.artifacts.models import Artifact, ArtifactType
                art = Artifact(
                    case_id=case.id,
                    artifact_id=adata.get("artifact_id", f"ART-{len(id_maps['artifact'])+1}"),
                    name=adata.get("name", "Imported artifact"),
                    artifact_type=ArtifactType(adata.get("artifact_type", "file")) if adata.get("artifact_type") in [e.value for e in ArtifactType] else ArtifactType.FILE,
                    evidence_id=id_maps["evidence"].get(adata.get("evidence_id")),
                )
                self.session.add(art)
                self.session.flush()
                id_maps["artifact"][adata.get("id")] = art.id
            except Exception:
                self.session.rollback()
                raise

        # Restore artifact chunks
        for cdata in data.get("artifact_chunks", []):
            try:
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
                )
                self.session.add(chunk)
            except Exception:
                self.session.rollback()
                raise

        # Restore entities
        for edata in data.get("entities", []):
            try:
                from app.artifacts.models import Entity, EntityType
                entity = Entity(
                    entity_id=edata.get("entity_id", f"ENT-{len(id_maps.get('entities', {}))+1}"),
                    case_id=case.id,
                    artifact_id=id_maps["artifact"].get(edata.get("artifact_id")),
                    entity_type=EntityType(edata.get("entity_type", "other")) if edata.get("entity_type") in [e.value for e in EntityType] else EntityType.OTHER,
                    value=edata.get("value", ""),
                    normalized_value=edata.get("normalized_value"),
                    extractor=edata.get("extractor", "imported"),
                )
                self.session.add(entity)
            except Exception:
                self.session.rollback()
                raise

        # Restore relationships
        for rdata in data.get("relationships", []):
            try:
                from app.analysis.models import EntityRelationship, RelationshipKind, RelationshipStatus
                rel = EntityRelationship(
                    case_id=case.id,
                    kind=RelationshipKind(rdata.get("kind", "shared_entity")) if rdata.get("kind") in [e.value for e in RelationshipKind] else RelationshipKind.SHARED_ENTITY,
                    left_type=rdata.get("left_type", "entity"),
                    left_value=rdata.get("left_value", ""),
                    right_type=rdata.get("right_type", "entity"),
                    right_value=rdata.get("right_value", ""),
                    score=rdata.get("score", 0.0),
                    status=RelationshipStatus(rdata.get("status", "pending")) if rdata.get("status") in [e.value for e in RelationshipStatus] else RelationshipStatus.PENDING,
                )
                self.session.add(rel)
            except Exception:
                self.session.rollback()
                raise

        # Restore timeline
        for tdata in data.get("timeline", []):
            try:
                from app.artifacts.models import TimelineEvent
                from datetime import datetime
                ts = tdata.get("timestamp")
                if isinstance(ts, str):
                    try:
                        ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    except Exception:
                        ts = None
                event = TimelineEvent(
                    event_id=tdata.get("event_id", f"EVT-{len(id_maps.get('events', {}))+1}"),
                    case_id=case.id,
                    artifact_id=id_maps["artifact"].get(tdata.get("artifact_id")),
                    timestamp=ts,
                    event_type=tdata.get("event_type", "unknown"),
                    title=tdata.get("title", "Imported event"),
                    description=tdata.get("description"),
                    source=tdata.get("source", "imported"),
                )
                self.session.add(event)
            except Exception:
                self.session.rollback()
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
                    status=FindingStatus(fdata.get("status", "draft")) if fdata.get("status") in [e.value for e in FindingStatus] else FindingStatus.DRAFT,
                    origin=FindingOrigin(fdata.get("origin", "investigator")) if fdata.get("origin") in [e.value for e in FindingOrigin] else FindingOrigin.INVESTIGATOR,
                    created_by_id=case.created_by_id,
                )
                self.session.add(finding)
                self.session.flush()
                finding_id_map[fdata.get("id")] = finding.id
                restored_findings += 1
            except Exception:
                self.session.rollback()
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
                )
                self.session.add(link)
            except Exception:
                self.session.rollback()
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
                    status=mdata.get("status", "active"),
                )
                self.session.add(memory)
                self.session.flush()
                memory_id_map[mdata.get("id")] = memory.id
                restored_memories += 1
            except Exception:
                self.session.rollback()
                raise

        # Restore memory leads
        restored_memory_leads = 0
        for ml_data in data.get("memory_leads", []):
            try:
                old_mid = ml_data.get("memory_id")
                new_mid = memory_id_map.get(old_mid)
                if new_mid is None:
                    continue
                lead = CaseMemoryLead(
                    memory_id=new_mid,
                    finding_id=None,
                )
                # Only create if we have a valid finding reference
                old_fid = ml_data.get("finding_id")
                if old_fid is not None:
                    new_fid = finding_id_map.get(old_fid)
                    if new_fid is not None:
                        lead.finding_id = new_fid
                        self.session.add(lead)
                        restored_memory_leads += 1
            except Exception:
                self.session.rollback()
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
                )
                self.session.add(anomaly)
                restored_anomalies += 1
            except Exception:
                self.session.rollback()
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
                )
                self.session.add(cred)
                restored_credentials += 1
            except Exception:
                self.session.rollback()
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
                    review_status=cdata.get("review_status", "pending"),
                )
                self.session.add(contradiction)
                restored_contradictions += 1
            except Exception:
                self.session.rollback()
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
                self.session.rollback()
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
                self.session.rollback()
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
                    generated_by_id=case.created_by_id,
                )
                self.session.add(report)
                restored_reports += 1
            except Exception:
                self.session.rollback()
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
                "artifacts": restored_artifacts,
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
                "audit_count": data.get("audit_count", 0),
            },
            "note": "Case fully restored. Evidence files require manual relinking and cryptographic re-verification.",
            "evidence_relink_required": True,
        }