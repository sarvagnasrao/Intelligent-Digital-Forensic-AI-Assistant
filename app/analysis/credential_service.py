"""Masked credential-like indicator detection for case artifacts."""
from __future__ import annotations

import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analysis.models import CredentialIndicator
from app.artifacts.models import Artifact


_PATTERNS = (
    ("password", re.compile(r"(?i)(?:password|passwd|pwd)\s*[:=]\s*([^\s,;]{4,})")),
    ("api_key", re.compile(r"(?i)(?:api[_-]?key|apikey)\s*[:=]\s*([A-Za-z0-9_\-]{8,})")),
    ("token", re.compile(r"(?i)(?:token|secret)\s*[:=]\s*([A-Za-z0-9_\-\.]{8,})")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----")),
)


class CredentialService:
    def __init__(self, session: Session):
        self.session = session

    def detect(self, case_id: int) -> int:
        artifacts = list(self.session.execute(
            select(Artifact).where(Artifact.case_id == case_id)
        ).scalars().all())
        self.session.execute(delete(CredentialIndicator).where(CredentialIndicator.case_id == case_id))
        written = 0
        for artifact in artifacts:
            text = artifact.content_text or ""
            for indicator_type, pattern in _PATTERNS:
                for match in pattern.finditer(text):
                    value = match.group(1) if match.groups() else "REDACTED"
                    masked = value[:2] + "***" + value[-2:] if len(value) > 4 else "***"
                    self.session.add(CredentialIndicator(
                        case_id=case_id,
                        artifact_id=artifact.id,
                        indicator_type=indicator_type,
                        masked_value=masked,
                        source_ref=artifact.artifact_id or artifact.source_path,
                    ))
                    written += 1
        self.session.flush()
        return written