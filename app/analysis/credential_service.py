"""Masked credential-like indicator detection for case artifacts.

Only masked indicators are persisted; the matched secret value is never
written to the database, logs or findings. Detection is deterministic and
source-linked. Observations are upserted by a content key so a re-scan updates
the existing row in place rather than deleting and recreating history. Rows no
longer produced are marked obsolete (``status`` column when available,
otherwise an idempotent marker appended to ``source_ref``) and are never
deleted.

Proposed migration for Master (not created here): add
``credential_indicators.content_key VARCHAR(64)`` (indexed) and
``credential_indicators.status VARCHAR(16) NOT NULL DEFAULT 'active'`` with a
unique constraint on ``(case_id, content_key)``.
"""
from __future__ import annotations

import hashlib
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.models import CredentialIndicator
from app.artifacts.models import Artifact

OBSOLETE_MARKER = "\n[idfa:obsolete]"

_PATTERNS = (
    ("password", re.compile(r"(?i)(?:password|passwd|pwd)\s*[:=]\s*([^\s,;]{4,})")),
    ("api_key", re.compile(r"(?i)(?:api[_-]?key|apikey)\s*[:=]\s*([A-Za-z0-9_\-]{8,})")),
    ("token", re.compile(r"(?i)(?:token|secret)\s*[:=]\s*([A-Za-z0-9_\-\.]{8,})")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----")),
)


def _supports_status() -> bool:
    return hasattr(CredentialIndicator, "status")


def _source_identity(artifact_id: int | None, source_ref: str | None) -> str:
    return f"artifact:{artifact_id}" if artifact_id is not None else f"source:{source_ref or ''}"


def _content_key(
    case_id: int, indicator_type: str, artifact_id: int | None,
    source_ref: str | None, masked_value: str,
) -> str:
    payload = "|".join((
        str(case_id), indicator_type, _source_identity(artifact_id, source_ref), masked_value,
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _row_key(row: CredentialIndicator) -> str:
    clean_ref = (row.source_ref or "").split(OBSOLETE_MARKER)[0] or None
    return _content_key(row.case_id, row.indicator_type, row.artifact_id, clean_ref, row.masked_value)


def is_obsolete(row: CredentialIndicator) -> bool:
    if getattr(row, "status", None) == "obsolete":
        return True
    return OBSOLETE_MARKER in (row.source_ref or "")


def mask_value(value: str) -> str:
    """Return a non-reversible display form; short values are fully masked."""
    if len(value) <= 4:
        return "***"
    return value[:2] + "***" + value[-2:]


class CredentialService:
    def __init__(self, session: Session):
        self.session = session

    def detect(self, case_id: int) -> int:
        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        existing = list(self.session.execute(
            select(CredentialIndicator).where(CredentialIndicator.case_id == case_id)
        ).scalars().all())
        by_key: dict[str, CredentialIndicator] = {}
        for row in existing:
            by_key.setdefault(_row_key(row), row)

        has_status = _supports_status()
        seen: set[str] = set()
        written = 0
        for artifact in artifacts:
            source_ref = artifact.artifact_id or artifact.source_path
            text = artifact.content_text or ""
            for indicator_type, pattern in _PATTERNS:
                for match in pattern.finditer(text):
                    value = match.group(1) if match.groups() else "REDACTED"
                    masked = mask_value(value)
                    key = _content_key(case_id, indicator_type, artifact.id, source_ref, masked)
                    seen.add(key)
                    row = by_key.get(key)
                    if row is None:
                        row = CredentialIndicator(
                            case_id=case_id,
                            artifact_id=artifact.id,
                            indicator_type=indicator_type,
                            masked_value=masked,
                            source_ref=source_ref,
                        )
                        if has_status:
                            row.status = "active"
                        if hasattr(row, "content_key"):
                            row.content_key = key
                        self.session.add(row)
                        by_key[key] = row
                        written += 1
                    elif has_status and row.status == "obsolete":
                        # Reappearing indicator: revive the original row.
                        row.status = "active"
                        row.source_ref = (row.source_ref or "").split(OBSOLETE_MARKER)[0] or source_ref
                        written += 1
        for key, row in by_key.items():
            if key in seen:
                continue
            if has_status:
                if row.status != "obsolete":
                    row.status = "obsolete"
            elif OBSOLETE_MARKER not in (row.source_ref or ""):
                row.source_ref = (row.source_ref or "") + OBSOLETE_MARKER
        self.session.flush()
        return written
