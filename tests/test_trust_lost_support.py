"""A reviewed finding that loses a linked source has to be reviewed again."""
from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import select

from app.artifacts.service import SearchService
from app.audit.models import AuditEvent
from app.auth.models import Case, User
from app.evidence.models import Evidence
from app.evidence.service import EvidenceService
from app.examination.service import ExaminationService
from app.findings.models import FindingStatus
from app.findings.service import FindingService
from tests.test_search import add_artifact, session  # noqa: F401


def reviewed_finding(session, artifact, review="verify_finding"):  # noqa: F811
    user = session.query(User).one()
    case = session.query(Case).one()
    service = FindingService(session)
    finding = service.create_finding(case.id, "T", "D", user)
    service.link_artifact(finding.id, artifact.id, actor=user)
    getattr(service, review)(finding.id, user, "Original review")
    session.commit()
    return user, case, finding


def invalidations(session):  # noqa: F811
    return session.scalars(
        select(AuditEvent).where(AuditEvent.action == "invalidate_review")
    ).all()


def assert_needs_review(session, finding, user):  # noqa: F811
    assert finding.status == FindingStatus.DRAFT
    assert finding.verified_by_id is None
    assert finding.verified_at is None
    assert "Review needed" in finding.verification_notes
    [event] = invalidations(session)
    assert event.user_id == user.id
    details = json.loads(event.details_json)
    assert details["previous_review_notes"] == "Original review"
    assert details["previous_reviewer_id"] == user.id


@pytest.mark.parametrize("review", ["verify_finding", "reject_finding"])
def test_deleting_a_linked_artifact_returns_the_finding_to_draft(session, review):  # noqa: F811
    artifact = add_artifact(session, artifact_id="ART-1", name="a.txt", path="/a.txt")
    user, case, finding = reviewed_finding(session, artifact, review)

    assert SearchService(session).delete_artifact(case.id, artifact.id, user)

    assert_needs_review(session, finding, user)


def test_deleting_an_unlinked_artifact_leaves_the_review_alone(session):  # noqa: F811
    linked = add_artifact(session, artifact_id="ART-1", name="a.txt", path="/a.txt")
    other = add_artifact(session, artifact_id="ART-2", name="b.txt", path="/b.txt")
    user, case, finding = reviewed_finding(session, linked)

    assert SearchService(session).delete_artifact(case.id, other.id, user)

    assert finding.status == FindingStatus.VERIFIED
    assert finding.verification_notes == "Original review"
    assert invalidations(session) == []


def test_removing_evidence_returns_an_ordinary_finding_to_draft(session):  # noqa: F811
    artifact = add_artifact(session, artifact_id="ART-1", name="a.txt", path="/a.txt")
    user, _, finding = reviewed_finding(session, artifact)
    evidence = session.query(Evidence).one()

    assert EvidenceService(session).remove_evidence(evidence.id, user, "Withdrawn")

    assert_needs_review(session, finding, user)


def test_reexamination_reopens_an_ordinary_finding_only_when_text_changes(session):  # noqa: F811
    artifact = add_artifact(
        session, artifact_id="ART-1", name="a.txt", path="/a.txt", content="paid on Monday"
    )
    user, case, finding = reviewed_finding(session, artifact)
    service = ExaminationService(session)

    def ingest(text):
        found = {"path": "/a.txt", "name": "a.txt", "content_text": text}
        asyncio.run(service._create_artifact_records(
            case.id, artifact.evidence_id, None, {"artifacts": [found]},
            commit_interval=False,
        ))

    ingest("paid on Monday")
    assert finding.status == FindingStatus.VERIFIED

    ingest("paid on Friday")
    assert finding.status == FindingStatus.DRAFT
    assert "extracted text changed" in finding.verification_notes
    [event] = invalidations(session)
    assert json.loads(event.details_json)["previous_review_notes"] == "Original review"
