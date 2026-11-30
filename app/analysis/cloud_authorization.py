"""Bind automatic evidence disclosure to its exact configured destination."""
from __future__ import annotations

import hashlib
import json


def cloud_evidence_scope(selection: dict) -> str:
    identity = [
        selection["connection_id"],
        selection["endpoint"].strip().rstrip("/"),
        selection["model"],
    ]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def authorize_destination(
    session,
    case_id: int,
    *,
    connection_id: str,
    endpoint: str,
    model: str,
    required: bool = False,
) -> bool:
    """LEGACY ONLY: read the pre-027 case-level consent flag.

    Kept for display and migration compatibility; production authorization
    decisions must use ``app.analysis.cloud_consent.authorize`` with an exact
    purpose and destination (migration 027 is authoritative). No production
    path may call this function to permit an egress: a legacy flag cannot
    express a purpose-specific revocation. The caller is responsible for
    validating the provider and endpoint transport independently.
    """
    from sqlalchemy import select

    from app.analysis.cloud_client import CloudAnalysisError
    from app.auth.models import Case, User

    def deny(message: str) -> bool:
        if required:
            raise CloudAnalysisError(message)
        return False

    if session is None or not isinstance(case_id, int) or case_id <= 0:
        return deny("A valid case session is required for cloud disclosure")
    fields = {
        "connection_id": connection_id,
        "endpoint": endpoint,
        "model": model,
    }
    for name, value in fields.items():
        if not isinstance(value, str) or not value.strip() or len(value) > 512:
            return deny(f"The cloud {name} selection is invalid")
    selection = {
        "connection_id": connection_id.strip(),
        "endpoint": endpoint.strip().rstrip("/"),
        "model": model.strip(),
    }
    scope = cloud_evidence_scope(selection)
    authorized = session.scalar(
        select(Case.id)
        .join(User, User.id == Case.cloud_ai_consent_by_id)
        .where(
            Case.id == case_id,
            Case.archived_at.is_(None),
            Case.status != "closed",
            Case.cloud_ai_consent_at.is_not(None),
            Case.cloud_evidence_scope == scope,
            User.is_active.is_(True),
        )
    )
    if not authorized:
        return deny("The selected cloud destination is not authorized for this case")
    return True
