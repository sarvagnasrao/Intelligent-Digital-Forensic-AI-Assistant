"""Purpose-scoped, destination-scoped cloud consent for every disclosure path.

A single case-level flag cannot describe four different destinations (chat,
evidence analysis, embeddings and investigation planning). This service stores
one explicit authorization per purpose and exact destination, keeps revoked
rows as history, and never lets authorizing one purpose or destination revoke
another.

The legacy ``Case.cloud_ai_consent_at`` / ``cloud_evidence_scope`` contract is
retained as a compatibility fallback for chat and evidence analysis only.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

PURPOSES = frozenset({"chat", "evidence", "embeddings", "planning"})
LEGACY_PURPOSES = frozenset({"chat", "evidence"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def destination_scope(
    purpose: str,
    provider: str,
    connection_id: str,
    endpoint: str,
    model: str,
) -> str:
    """Exact, purpose-specific identity of a cloud destination."""
    if purpose not in PURPOSES:
        raise ValueError(f"Unsupported cloud consent purpose: {purpose}")
    identity = [
        purpose,
        (provider or "").strip().casefold(),
        (connection_id or "").strip(),
        (endpoint or "").strip().rstrip("/"),
        (model or "").strip(),
    ]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validate_destination(
    purpose: str, provider: str, connection_id: str, endpoint: str, model: str
) -> None:
    if purpose not in PURPOSES:
        raise ValueError(f"Unsupported cloud consent purpose: {purpose}")
    for name, value in {
        "provider": provider, "connection_id": connection_id,
        "endpoint": endpoint, "model": model,
    }.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Cloud consent requires a valid {name}")
    if len(endpoint) > 512 or len(connection_id) > 256 or len(model) > 512:
        raise ValueError("Cloud consent destination fields exceed supported lengths")


def grant_consent(
    session: Session,
    user,
    case_id: int,
    *,
    purpose: str,
    provider: str,
    connection_id: str,
    endpoint: str,
    model: str,
):
    """Authorize one purpose/destination pair and return the active row."""
    from app.analysis.models import CloudDestinationConsent
    from app.auth.models import Case
    from app.auth.service import AuthService

    _validate_destination(purpose, provider, connection_id, endpoint, model)
    if user is None or not getattr(user, "is_active", False):
        raise PermissionError("An active investigator must authorize cloud disclosure")
    case = session.get(Case, case_id)
    if case is None or case.archived_at is not None or case.status == "closed":
        raise PermissionError("Cloud disclosure requires an active case")
    if not AuthService(session).user_can_write_case(user, case_id):
        raise PermissionError("Investigator lacks write access to this case")

    scope = destination_scope(purpose, provider, connection_id, endpoint, model)
    existing = session.scalar(
        select(CloudDestinationConsent).where(
            CloudDestinationConsent.case_id == case_id,
            CloudDestinationConsent.purpose == purpose,
            CloudDestinationConsent.scope_hash == scope,
            CloudDestinationConsent.revoked_at.is_(None),
        )
    )
    if existing is not None:
        return existing
    row = CloudDestinationConsent(
        case_id=case_id,
        authorized_by_id=user.id,
        purpose=purpose,
        provider=provider.strip().casefold(),
        connection_id=connection_id.strip(),
        endpoint=endpoint.strip().rstrip("/"),
        model=model.strip(),
        scope_hash=scope,
        consent_at=_now(),
    )
    session.add(row)
    session.flush()
    return row


def revoke_consent(
    session: Session, case_id: int, purpose: str, scope_hash: str, user
) -> bool:
    """Revoke one active consent row; historic rows remain untouched."""
    if purpose not in PURPOSES or user is None:
        return False
    from app.analysis.models import CloudDestinationConsent

    rows = list(session.execute(
        select(CloudDestinationConsent).where(
            CloudDestinationConsent.case_id == case_id,
            CloudDestinationConsent.purpose == purpose,
            CloudDestinationConsent.scope_hash == scope_hash,
            CloudDestinationConsent.revoked_at.is_(None),
        )
    ).scalars().all())
    for row in rows:
        row.revoked_at = _now()
        row.revoked_by_id = user.id
    session.flush()
    return bool(rows)


def revoke_purpose(session: Session, case_id: int, purpose: str, user) -> int:
    """Revoke all active consents for one purpose in a case."""
    if purpose not in PURPOSES or user is None:
        return 0
    from app.analysis.models import CloudDestinationConsent

    rows = list(session.execute(
        select(CloudDestinationConsent).where(
            CloudDestinationConsent.case_id == case_id,
            CloudDestinationConsent.purpose == purpose,
            CloudDestinationConsent.revoked_at.is_(None),
        )
    ).scalars().all())
    for row in rows:
        row.revoked_at = _now()
        row.revoked_by_id = user.id
    session.flush()
    return len(rows)


def list_consents(session: Session, case_id: int, purpose: str | None = None):
    """Return consent rows for a case, newest first; includes revocations."""
    from app.analysis.models import CloudDestinationConsent

    stmt = select(CloudDestinationConsent).where(
        CloudDestinationConsent.case_id == case_id
    )
    if purpose is not None:
        stmt = stmt.where(CloudDestinationConsent.purpose == purpose)
    return list(session.execute(stmt.order_by(CloudDestinationConsent.id.desc())).scalars().all())


def authorize(
    session: Session,
    case_id: int,
    purpose: str,
    *,
    provider: str,
    connection_id: str,
    endpoint: str,
    model: str,
) -> bool:
    """Return True only for an active case with an active, exact consent."""
    _validate_destination(purpose, provider, connection_id, endpoint, model)
    from app.analysis.models import CloudDestinationConsent
    from app.auth.models import Case, User

    case = session.scalar(
        select(Case).where(
            Case.id == case_id,
            Case.archived_at.is_(None),
            Case.status != "closed",
        )
    )
    if case is None:
        return False
    scope = destination_scope(purpose, provider, connection_id, endpoint, model)
    row = session.scalar(
        select(CloudDestinationConsent.id)
        .join(User, User.id == CloudDestinationConsent.authorized_by_id)
        .where(
            CloudDestinationConsent.case_id == case_id,
            CloudDestinationConsent.purpose == purpose,
            CloudDestinationConsent.scope_hash == scope,
            CloudDestinationConsent.revoked_at.is_(None),
            User.is_active.is_(True),
        )
    )
    if row is not None:
        return True
    # Legacy compatibility: chat/evidence consent stored on the case.
    if purpose in LEGACY_PURPOSES and case.cloud_ai_consent_at is not None:
        from app.analysis.cloud_authorization import cloud_evidence_scope

        legacy_scope = cloud_evidence_scope({
            "connection_id": connection_id,
            "endpoint": endpoint,
            "model": model,
        })
        if case.cloud_evidence_scope == legacy_scope:
            authorizer = session.get(User, case.cloud_ai_consent_by_id)
            if authorizer is not None and authorizer.is_active:
                return True
    return False
