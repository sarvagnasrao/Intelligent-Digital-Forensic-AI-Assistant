"""Versioned case bundle export and import with integrity checks."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.artifacts.models import Artifact
from app.audit.models import AuditEvent
from app.auth.models import Case
from app.evidence.models import Evidence
from app.findings.models import Finding


BUNDLE_VERSION = 1


class CaseBundleService:
    def __init__(self, session: Session, actor=None):
        self.session = session
        self.actor = actor

    def export_case(self, case_id: int, destination: Path) -> Path:
        if self.actor is None:
            raise PermissionError("An authorized actor is required for bundle export")
        from app.auth.service import AuthService
        if not AuthService(self.session).user_can_write_case(self.actor, case_id):
            raise PermissionError("Write access to the case is required for bundle export")
        case = self.session.get(Case, case_id)
        if case is None:
            raise ValueError("Case not found")
        evidence = list(self.session.execute(
            __import__("sqlalchemy").select(Evidence).where(Evidence.case_id == case_id)
        ).scalars().all())
        artifacts = list(self.session.execute(
            __import__("sqlalchemy").select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        findings = list(self.session.execute(
            __import__("sqlalchemy").select(Finding).where(Finding.case_id == case_id)
        ).scalars().all())
        audit = list(self.session.execute(
            __import__("sqlalchemy").select(AuditEvent).where(AuditEvent.case_id == case_id)
        ).scalars().all())

        bundle = {
            "version": BUNDLE_VERSION,
            "case": {
                "title": getattr(case, "title", None),
                "description": getattr(case, "description", None),
                "status": getattr(case, "status", None),
            },
            "evidence": [{"id": e.id, "evidence_id": e.evidence_id, "name": getattr(e, "name", None)} for e in evidence],
            "artifacts": [{"id": a.id, "artifact_id": a.artifact_id, "name": a.name} for a in artifacts],
            "findings": [{"id": f.id, "title": f.title, "status": f.status.value} for f in findings],
            "audit_count": len(audit),
        }
        payload = json.dumps(bundle, sort_keys=True, ensure_ascii=False).encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()
        destination = Path(destination)
        destination.write_bytes(payload)
        sidecar = destination.with_suffix(destination.suffix + ".sha256")
        sidecar.write_text(digest, encoding="utf-8")
        return destination

    def verify_bundle(self, path: Path) -> bool:
        path = Path(path)
        payload = path.read_bytes()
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
        data = json.loads(path.read_bytes().decode("utf-8"))
        if data.get("version") != BUNDLE_VERSION:
            raise ValueError("Unsupported bundle version")
        case_data = data.get("case") or {}
        # Create a new case record from the bundle (no overwrite).
        import uuid
        from app.auth.models import Case
        case = Case(
            case_id=f"CASE-{uuid.uuid4().hex[:8].upper()}",
            title=f"{case_data.get('title') or 'Imported case'} (imported)",
            description=case_data.get("description"),
            status=case_data.get("status") or "open",
            created_by_id=self.actor.id if self.actor is not None and hasattr(self.actor, "id") else None,
        )
        self.session.add(case)
        self.session.flush()
        # Restore findings from bundle if present
        restored_findings = 0
        for fdata in data.get("findings", []):
            try:
                from app.findings.models import Finding, FindingOrigin, FindingStatus
                finding = Finding(
                    finding_id=f"F{restored_findings + 1:03d}",
                    case_id=case.id,
                    title=fdata.get("title", "Imported finding"),
                    description=fdata.get("description", ""),
                    status=FindingStatus.DRAFT,
                    origin=FindingOrigin.INVESTIGATOR,
                    created_by_id=case.created_by_id,
                )
                self.session.add(finding)
                restored_findings += 1
            except Exception:
                pass
        self.session.flush()
        return {
            "version": data["version"],
            "case_id": case.id,
            "imported": True,
            "restored_findings": restored_findings,
            "note": "Case and findings restored; evidence and artifacts require re-registration.",
        }