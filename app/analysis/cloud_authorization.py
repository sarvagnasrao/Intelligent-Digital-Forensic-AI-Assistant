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
    """Check the full destination-scoped disclosure contract for one case.

    This is the shared contract for every cloud path that transmits case data
    (passage analysis, chat and embeddings). It verifies an active case, an
    active authorizing user, explicit consent and an exact match of the
    connection/endpoint/model destination scope. The caller is responsible for
    validating the provider and the endpoint transport before calling here.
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
