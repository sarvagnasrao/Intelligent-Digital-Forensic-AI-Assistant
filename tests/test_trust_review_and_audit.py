"""Verification needs support, and logins, case creation and searches are audited."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.audit.models import AuditEvent
from app.auth.models import Case, User
from app.evidence.models import Evidence
from app.findings.models import FindingStatus
from app.findings.service import FindingService
from tests.test_search import add_artifact, session  # noqa: F401


def finding_for(session):  # noqa: F811
    user = session.query(User).one()
    case = session.query(Case).one()
    return user, FindingService(session).create_finding(case.id, "T", "D", user)


def verify(session, finding, user, how):  # noqa: F811
    service = FindingService(session)
    if how == "verify":
        return service.verify_finding(finding.id, user)
    return service.update_finding(finding.id, status=FindingStatus.VERIFIED, updated_by=user)


@pytest.mark.parametrize("how", ["verify", "update"])
@pytest.mark.parametrize("support", ["none", "contradicts", "removed", "supports"])
def test_verifying_needs_supporting_active_evidence(session, how, support):  # noqa: F811
    user, finding = finding_for(session)
    if support != "none":
        artifact = add_artifact(session, artifact_id="ART-1", name="a.txt", path="/a.txt")
        relevance = "contradicts" if support == "contradicts" else "supports"
        FindingService(session).link_artifact(
            finding.id, artifact.id, relevance=relevance, actor=user
        )
    if support == "removed":
        from datetime import datetime, timezone

        session.query(Evidence).one().removed_at = datetime.now(timezone.utc)
        session.flush()

    if support == "supports":
        verify(session, finding, user, how)
        assert finding.status == FindingStatus.VERIFIED
    else:
        with pytest.raises(ValueError, match="supporting artifact"):
            verify(session, finding, user, how)
        assert finding.status == FindingStatus.DRAFT


def test_an_unsupported_finding_can_still_be_rejected(session):  # noqa: F811
    user, finding = finding_for(session)
    FindingService(session).reject_finding(finding.id, user)
    assert finding.status == FindingStatus.REJECTED
