"""Versioned, integrity-checked IDFA case metadata bundles.

Raw forensic evidence files are deliberately not embedded. The manifest preserves
case records and provenance metadata; a future restore must explicitly relink and
re-verify each original evidence source before it can be treated as available.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import zipfile
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import Case, User
from app.auth.service import AuthService
from app.audit.service import AuditService


FORMAT_NAME = "idfa-case-metadata-bundle"
SCHEMA_VERSION = 1
MAX_BUNDLE_BYTES = 100 * 1024 * 1024
MAX_RECORDS = 1_000_000
_MANIFEST_NAME = "manifest.json"
_DIGEST_NAME = "manifest.sha256"


def _json_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bytes):
        import base64
        return {"encoding": "base64", "value": base64.b64encode(value).decode("ascii")}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _serialize(row: Any) -> dict[str, Any]:
    return {column.key: _json_value(getattr(row, column.key)) for column in row.__table__.columns}


class CaseBundleService:
    """Export authorized case metadata and validate bundles without unsafe restore."""

    def __init__(self, session: Session):
        self.session = session
        self.auth = AuthService(session)

    def export_case(self, case_id: int, destination: Path, *, actor: User) -> Path:
        """Write a bounded ZIP bundle with a SHA-256 manifest digest.

        Evidence bytes are never copied. Original paths and cryptographic hashes
        are included only as relinking references and must be independently
        re-verified after any future restoration.
        """
        persisted_actor = self.auth.require_case_access(actor, case_id)
        case = self.session.scalar(select(Case).where(
            Case.id == case_id, Case.archived_at.is_(None)
        ))
        if case is None:
            raise ValueError("The requested active case is unavailable.")

        from app.ai.models import AIChatMessage, CaseMemory, CaseMemoryLead
        from app.analysis.models import (
            AnalysisJob, AnomalyObservation, CloudAnalysisPassage,
            ContradictionObservation, CredentialIndicator, EntityRelationship,
            Watchlist, WatchlistMatch,
        )
        from app.artifacts.models import Artifact, ArtifactChunk, Entity, TimelineEvent
        from app.audit.models import AuditEvent
        from app.evidence.models import CustodyEvent, Evidence, EvidenceHash
        from app.examination.models import ExaminationJob, ExaminationResult
        from app.findings.models import Finding, FindingArtifactLink
        from app.reports.models import Report

        evidence_rows = list(self.session.scalars(
            select(Evidence).where(Evidence.case_id == case_id).order_by(Evidence.id)
        ).all())
        evidence_ids = [row.id for row in evidence_rows]
        examination_rows = list(self.session.scalars(
            select(ExaminationJob).where(ExaminationJob.case_id == case_id).order_by(ExaminationJob.id)
        ).all())
        examination_ids = [row.id for row in examination_rows]
        artifact_rows = list(self.session.scalars(
            select(Artifact).where(Artifact.case_id == case_id).order_by(Artifact.id)
        ).all())
        artifact_ids = [row.id for row in artifact_rows]
        finding_rows = list(self.session.scalars(
            select(Finding).where(Finding.case_id == case_id).order_by(Finding.id)
        ).all())
        finding_ids = [row.id for row in finding_rows]
        memory_rows = list(self.session.scalars(
            select(CaseMemory).where(CaseMemory.case_id == case_id).order_by(CaseMemory.id)
        ).all())
        memory_ids = [row.id for row in memory_rows]
        watchlist_rows = list(self.session.scalars(
            select(Watchlist).where(Watchlist.case_id == case_id).order_by(Watchlist.id)
        ).all())
        watchlist_ids = [row.id for row in watchlist_rows]
        analysis_rows = list(self.session.scalars(
            select(AnalysisJob).where(AnalysisJob.case_id == case_id).order_by(AnalysisJob.id)
        ).all())
        analysis_ids = [row.id for row in analysis_rows]

        def rows(model, condition):
            return [_serialize(row) for row in self.session.scalars(
                select(model).where(condition).order_by(model.id)
            ).all()]

        records = {
            "evidence": [_serialize(row) for row in evidence_rows],
            "evidence_hashes": rows(EvidenceHash, EvidenceHash.evidence_id.in_(evidence_ids)) if evidence_ids else [],
            "custody_events": rows(CustodyEvent, CustodyEvent.evidence_id.in_(evidence_ids)) if evidence_ids else [],
            "examinations": [_serialize(row) for row in examination_rows],
            "examination_results": rows(ExaminationResult, ExaminationResult.job_id.in_(examination_ids)) if examination_ids else [],
            "artifacts": [_serialize(row) for row in artifact_rows],
            "artifact_chunks": rows(ArtifactChunk, ArtifactChunk.artifact_id.in_(artifact_ids)) if artifact_ids else [],
            "entities": rows(Entity, Entity.case_id == case_id),
            "timeline_events": rows(TimelineEvent, TimelineEvent.case_id == case_id),
            "findings": [_serialize(row) for row in finding_rows],
            "finding_artifact_links": rows(FindingArtifactLink, FindingArtifactLink.finding_id.in_(finding_ids)) if finding_ids else [],
            "relationships": rows(EntityRelationship, EntityRelationship.case_id == case_id),
            "analysis_jobs": [_serialize(row) for row in analysis_rows],
            "cloud_passages": rows(CloudAnalysisPassage, CloudAnalysisPassage.job_id.in_(analysis_ids)) if analysis_ids else [],
            "anomalies": rows(AnomalyObservation, AnomalyObservation.case_id == case_id),
            "credential_indicators": rows(CredentialIndicator, CredentialIndicator.case_id == case_id),
            "contradictions": rows(ContradictionObservation, ContradictionObservation.case_id == case_id),
            "watchlists": [_serialize(row) for row in watchlist_rows],
            "watchlist_matches": rows(WatchlistMatch, WatchlistMatch.case_id == case_id),
            "ai_messages": rows(AIChatMessage, AIChatMessage.case_id == case_id),
            "case_memories": [_serialize(row) for row in memory_rows],
            "case_memory_leads": rows(CaseMemoryLead, CaseMemoryLead.memory_id.in_(memory_ids)) if memory_ids else [],
            "reports": rows(Report, Report.case_id == case_id),
            "audit_events": rows(AuditEvent, AuditEvent.case_id == case_id),
        }
        # Consent is never transferred to a new machine or imported case.
        case_data = _serialize(case)
        for key in ("cloud_ai_consent_at", "cloud_ai_consent_by_id", "cloud_evidence_scope"):
            case_data.pop(key, None)

        record_count = sum(len(value) for value in records.values())
        if record_count > MAX_RECORDS:
            raise ValueError("Case is too large for a single metadata bundle; export is limited to one million records.")

        manifest = {
            "format": FORMAT_NAME,
            "schema_version": SCHEMA_VERSION,
            "exported_at": datetime.now().astimezone().isoformat(),
            "source_case": case_data,
            "records": records,
            "limitations": [
                "Original forensic evidence bytes are not included.",
                "Evidence source paths are references only and may not exist on the destination machine.",
                "Evidence must be relinked and cryptographically re-verified before examination.",
                "Historical audit and custody records are exported as source records; they are not re-signed into the destination audit chain.",
                "Cloud consent is intentionally excluded and must be granted separately on the destination system.",
            ],
        }
        payload = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(payload) > MAX_BUNDLE_BYTES:
            raise ValueError("The case metadata exceeds the 100 MiB bundle limit.")
        digest = hashlib.sha256(payload).hexdigest()

        destination = Path(destination).expanduser()
        if destination.suffix.casefold() not in {".idfa", ".zip"}:
            destination = destination.with_suffix(".idfa")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr(_MANIFEST_NAME, payload)
            archive.writestr(_DIGEST_NAME, digest + "\n")

        AuditService(self.session).log_event(
            event_type="case", action="metadata_bundle_export", result="success",
            user=persisted_actor, case_id=case_id, target_type="case", target_id=case_id,
            details={"sha256": digest, "record_count": record_count, "evidence_count": len(evidence_rows)},
        )
        return destination

    @staticmethod
    def validate_bundle(source: Path) -> dict[str, Any]:
        """Validate the archive, digest, schema and resource bounds; no DB writes."""
        source = Path(source).expanduser()
        if not source.is_file():
            raise FileNotFoundError("Case bundle does not exist.")
        if source.stat().st_size > MAX_BUNDLE_BYTES:
            raise ValueError("Case bundle exceeds the 100 MiB size limit.")
        with zipfile.ZipFile(source, "r") as archive:
            infos = archive.infolist()
            names = [item.filename for item in infos]
            if sorted(names) != sorted([_MANIFEST_NAME, _DIGEST_NAME]) or len(names) != 2:
                raise ValueError("Bundle contains unexpected, missing or duplicate entries.")
            for info in infos:
                if info.file_size > MAX_BUNDLE_BYTES or info.filename.startswith(("/", "\\")) or ".." in Path(info.filename).parts:
                    raise ValueError("Bundle contains an unsafe path or oversized entry.")
            payload = archive.read(_MANIFEST_NAME)
            digest_text = archive.read(_DIGEST_NAME).decode("ascii").strip()
        actual_digest = hashlib.sha256(payload).hexdigest()
        if not digest_text or not hmac.compare_digest(actual_digest, digest_text):
            raise ValueError("Case bundle SHA-256 integrity verification failed.")
        try:
            manifest = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Case bundle manifest is not valid UTF-8 JSON.") from None
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_NAME:
            raise ValueError("Unsupported IDFA case bundle format.")
        if manifest.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("Unsupported IDFA case bundle schema version.")
        case = manifest.get("source_case")
        records = manifest.get("records")
        if not isinstance(case, dict) or not isinstance(records, dict):
            raise ValueError("Case bundle is missing its case or record manifest.")
        record_counts = {}
        total = 0
        for name, value in records.items():
            if not isinstance(name, str) or not isinstance(value, list):
                raise ValueError("Case bundle contains an invalid record collection.")
            record_counts[name] = len(value)
            total += len(value)
            if total > MAX_RECORDS:
                raise ValueError("Case bundle contains too many records.")
        return {
            "valid": True,
            "sha256": actual_digest,
            "source_case_id": case.get("case_id"),
            "title": case.get("title"),
            "record_count": total,
            "evidence_count": record_counts.get("evidence", 0),
            "artifact_count": record_counts.get("artifacts", 0),
            "finding_count": record_counts.get("findings", 0),
            "record_counts": record_counts,
            "restoration_performed": False,
            "limitations": manifest.get("limitations", []),
        }
