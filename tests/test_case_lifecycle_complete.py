"""Complete case lifecycle and archive behaviour (P02-01).

Synthetic, isolated data only: a throwaway config directory (tests/conftest.py)
and a temporary file-backed SQLite database. No real casework, production
configuration or external services are touched. All callers are persisted
active users; every mutation is re-read from the database before it is
asserted.
"""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.analysis.models import AnalysisJob, AnalysisJobStatus
from app.analysis.service import AnalysisService
from app.artifacts.models import Artifact, ArtifactType
from app.artifacts.service import SearchService
from app.audit.models import AuditEvent
from app.auth.models import Case, User, UserRole
from app.auth.service import AuthService
from app.cases.service import CaseService
from app.db import Base, load_all_models
from app.evidence.models import (
    CustodyEvent,
    Evidence,
    EvidenceHash,
    EvidenceStatus,
    HashAlgorithm,
)
from app.evidence.service import EvidenceService
from app.examination.models import ExaminationJob, ExaminationOperation, JobStatus
from app.examination.service import ExaminationService
from app.findings.models import Finding, FindingStatus
from app.findings.service import FindingService
from app.reports.models import Report, ReportFormat, ReportStatus
from app.reports.service import ReportService


def _forged(user: User, role: UserRole = UserRole.ADMIN) -> User:
    """Detached object claiming privileges the database does not grant."""
    return User(
        id=user.id, username=user.username, email=user.email,
        password_hash="x", full_name="Forged", role=role, is_active=True,
    )


@pytest.fixture
def lifecycle(tmp_path, config_home):
    """A fresh temp DB per test, with users, cases and one linked evidence graph."""
    load_all_models()
    db_path = tmp_path / "case_lifecycle.sqlite3"
    engine = create_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            admin = User(
                username="lc-admin", email="lc-admin@synthetic.test", password_hash="hash",
                full_name="LC Admin", role=UserRole.ADMIN, is_active=True,
            )
            investigator = User(
                username="lc-owner", email="lc-owner@synthetic.test", password_hash="hash",
                full_name="LC Owner", role=UserRole.INVESTIGATOR, is_active=True,
            )
            outsider = User(
                username="lc-outsider", email="lc-outsider@synthetic.test", password_hash="hash",
                full_name="LC Outsider", role=UserRole.INVESTIGATOR, is_active=True,
            )
            reader = User(
                username="lc-reader", email="lc-reader@synthetic.test", password_hash="hash",
                full_name="LC Reader", role=UserRole.READ_ONLY, is_active=True,
            )
            inactive = User(
                username="lc-inactive", email="lc-inactive@synthetic.test", password_hash="hash",
                full_name="LC Inactive", role=UserRole.INVESTIGATOR, is_active=False,
            )
            session.add_all([admin, investigator, outsider, reader, inactive])
            session.flush()

            cases = CaseService(session)
            case = cases.create_case(
                "LC-MAIN-0001", "Vault traversal", "Synthetic evidence vault",
                "Trace synthetic leads", "high", investigator,
                assignee_id=investigator.id,
            )
            other = cases.create_case(
                "LC-OTHER-0002", "Unrelated ledger", "Different synthetic subject",
                None, "low", outsider, assignee_id=outsider.id,
            )
            hold = cases.create_case(
                "LC-HOLD-0003", "Pending review", "Synthetic hold subject",
                None, "medium", investigator, assignee_id=admin.id,
            )
            cases.update_case(hold.id, status="on_hold", actor=investigator)
            archived = cases.create_case(
                "LC-ARCH-0004", "Archived dossier", "Archived synthetic subject",
                None, "critical", investigator, assignee_id=investigator.id,
            )
            assert cases.archive_case(
                archived.id, admin, "Synthetic archival for lifecycle tests"
            )

            source = tmp_path / "lc-synthetic-source.bin"
            source.write_bytes(b"synthetic lifecycle fixture")
            digest = __import__("hashlib").sha256(source.read_bytes()).hexdigest()

            evidence = Evidence(
                evidence_id="LC-E-001", case_id=case.id, name="Synthetic image",
                source_path=str(source), size_bytes=source.stat().st_size,
                status=EvidenceStatus.REGISTERED, registered_by_id=investigator.id,
            )
            removed_evidence = Evidence(
                evidence_id="LC-E-002", case_id=case.id, name="Removed item",
                source_path=str(source), status=EvidenceStatus.REGISTERED,
                registered_by_id=investigator.id, removed_at=datetime.now(UTC),
                removed_by_id=investigator.id,
            )
            archived_evidence = Evidence(
                evidence_id="LC-E-003", case_id=case.id, name="Archived item",
                source_path=str(source), status=EvidenceStatus.ARCHIVED,
                registered_by_id=investigator.id,
            )
            session.add_all([evidence, removed_evidence, archived_evidence])
            session.flush()
            reference_hash = EvidenceHash(
                evidence_id=evidence.id, algorithm=HashAlgorithm.SHA256,
                hash_value=digest, is_reference=True, calculated_by_id=investigator.id,
            )
            custody = CustodyEvent(
                evidence_id=evidence.id, event_type="registered",
                description="Synthetic evidence registered",
                performed_by_id=investigator.id,
            )
            exam = ExaminationJob(
                job_id="LC-EX-0001", case_id=case.id, evidence_id=evidence.id,
                operation=ExaminationOperation.FILE_TRAVERSAL,
                status=JobStatus.PENDING, created_by_id=investigator.id,
            )
            finding = Finding(
                finding_id="LC-F-001", case_id=case.id, title="Synthetic finding",
                description="Synthetic lifecycle finding", status=FindingStatus.DRAFT,
                created_by_id=investigator.id,
            )
            report = Report(
                report_id="LC-R-001", case_id=case.id, title="Synthetic report",
                format=ReportFormat.PDF, status=ReportStatus.COMPLETED,
                generated_by_id=investigator.id,
            )
            analysis = AnalysisJob(
                job_id="LC-ANL-0001", case_id=case.id, evidence_id=evidence.id,
                examination_job_id=exam.id, status=AnalysisJobStatus.PENDING,
            )
            artifact = Artifact(
                artifact_id="LC-A-001", case_id=case.id, evidence_id=evidence.id,
                examination_job_id=exam.id, name="synthetic.txt",
                artifact_type=ArtifactType.OTHER, content_text="synthetic lifecycle",
            )
            session.add_all([
                reference_hash, custody, exam, finding, report, analysis, artifact,
            ])
            session.commit()
            yield SimpleNamespace(
                session=session, engine=engine, tmp_path=tmp_path,
                admin=admin, investigator=investigator, outsider=outsider,
                reader=reader, inactive=inactive,
                case=case, other=other, hold=hold, archived=archived,
                evidence=evidence, removed_evidence=removed_evidence,
                archived_evidence=archived_evidence, reference_hash=reference_hash,
                custody=custody, exam=exam, finding=finding, report=report,
                analysis=analysis, artifact=artifact,
                cases=cases, auth=AuthService(session),
                evidence_service=EvidenceService(session),
                exams=ExaminationService(session),
                findings=FindingService(session),
                reports=ReportService(session),
                analysis_service=AnalysisService(session),
                search=SearchService(session),
            )
    finally:
        engine.dispose()


def _ids(cases) -> set[int]:
    return {case.id for case in cases}


# --------------------------------------------------------------- create / edit
def test_create_case_persists_all_fields_with_authenticated_actor(lifecycle):
    s = lifecycle
    created = s.cases.create_case(
        "LC-NEW-0005", "New synthetic case", "New description", "New objective",
        "critical", s.investigator, assignee_id=s.admin.id,
    )
    s.session.commit()

    assert created.case_id == "LC-NEW-0005"
    assert created.status == "open"
    assert created.closed_at is None
    assert created.archived_at is None
    assert created.created_by_id == s.investigator.id
    assert created.assignee_id == s.admin.id

    with Session(s.engine) as check:
        stored = check.get(Case, created.id)
        assert stored is not None
        assert (stored.case_id, stored.title, stored.description, stored.objective) == (
            "LC-NEW-0005", "New synthetic case", "New description", "New objective",
        )
        assert (stored.status, stored.priority, stored.assignee_id) == (
            "open", "critical", s.admin.id,
        )


def test_create_case_denies_inactive_read_only_forged_and_actorless(lifecycle):
    s = lifecycle
    before = s.session.execute(select(Case)).scalars().all()
    for actor in (None, s.reader, s.inactive, _forged(s.reader)):
        with pytest.raises(PermissionError):
            s.cases.create_case(
                "LC-BAD-0006", "Denied", None, None, "low", actor
            )
    with pytest.raises(ValueError, match="Invalid assignee"):
        s.cases.create_case(
            "LC-BAD-0007", "Bad assignee", None, None, "low",
            s.investigator, assignee_id=s.inactive.id,
        )
    assert _ids(s.session.execute(select(Case)).scalars().all()) == _ids(before)


def test_update_case_edits_every_field_and_persists(lifecycle):
    s = lifecycle
    updated = s.cases.update_case(
        s.case.id,
        title="Renamed vault",
        description="Updated description",
        objective="Updated objective",
        priority="critical",
        status="active",
        assignee_id=s.admin.id,
        actor=s.investigator,
    )
    assert updated is not None
    s.session.commit()

    with Session(s.engine) as check:
        stored = check.get(Case, s.case.id)
        assert (stored.title, stored.description, stored.objective) == (
            "Renamed vault", "Updated description", "Updated objective",
        )
        assert (stored.status, stored.priority, stored.assignee_id) == (
            "active", "critical", s.admin.id,
        )


def test_update_case_status_closed_and_reopen_keeps_closed_at_truthful(lifecycle):
    s = lifecycle
    svc = s.cases
    assert s.case.closed_at is None

    svc.update_case(s.case.id, status="closed", actor=s.investigator)
    closed_at = s.case.closed_at
    assert closed_at is not None

    # Repeating a close must not move the original closure time.
    svc.update_case(s.case.id, status="closed", actor=s.investigator)
    assert s.case.closed_at == closed_at

    # Every transition out of "closed" clears the stale timestamp.
    for reopen_status in ("active", "on_hold", "open"):
        svc.update_case(s.case.id, status="closed", actor=s.investigator)
        assert s.case.closed_at is not None
        svc.update_case(s.case.id, status=reopen_status, actor=s.investigator)
        assert s.case.status == reopen_status
        assert s.case.closed_at is None, f"stale closed_at after reopening to {reopen_status}"

    s.session.commit()
    with Session(s.engine) as check:
        assert check.get(Case, s.case.id).closed_at is None


def test_update_case_assignment_unassign_and_invalid_assignee(lifecycle):
    s = lifecycle
    svc = s.cases
    assert svc.update_case(
        s.case.id, assignee_id=s.admin.id, actor=s.investigator
    ).assignee_id == s.admin.id
    assert svc.update_case(
        s.case.id, assignee_id=0, actor=s.investigator
    ).assignee_id is None

    with pytest.raises(ValueError, match="Invalid assignee"):
        svc.update_case(
            s.case.id, assignee_id=s.inactive.id, actor=s.investigator
        )
    assert s.session.get(Case, s.case.id).assignee_id is None

    with pytest.raises(PermissionError):
        svc.update_case(s.case.id, assignee_id=s.admin.id, actor=s.outsider)
    assert s.session.get(Case, s.case.id).assignee_id is None


def test_update_case_denies_unauthorized_actors_without_mutation(lifecycle):
    s = lifecycle
    for actor in (None, s.outsider, s.reader, s.inactive, _forged(s.reader)):
        with pytest.raises(PermissionError):
            s.cases.update_case(s.case.id, title="Bypass", actor=actor)
        s.session.expire_all()
        assert s.session.get(Case, s.case.id).title == "Vault traversal"


# ------------------------------------------------------------- search / filter
def test_search_case_matches_id_title_and_description_case_insensitively(lifecycle):
    s = lifecycle
    assert _ids(s.cases.list_cases(s.admin, search="LC-MAIN")) == {s.case.id}
    assert _ids(s.cases.list_cases(s.admin, search="VAULT")) == {s.case.id}
    assert _ids(s.cases.list_cases(s.admin, search="different synthetic")) == {
        s.other.id
    }
    assert s.cases.list_cases(s.admin, search="no-such-case") == []
    # Search never widens scope for a non-admin.
    assert _ids(s.cases.list_cases(s.outsider, search="VAULT")) == set()


def test_filter_cases_by_status_priority_and_assignee(lifecycle):
    s = lifecycle
    assert _ids(s.cases.list_cases(s.admin, status="on_hold")) == {s.hold.id}
    assert _ids(s.cases.list_cases(s.admin, priority="high")) == {s.case.id}
    assert _ids(s.cases.list_cases(s.admin, assignee_id=s.investigator.id)) == {
        s.case.id
    }
    assert _ids(s.cases.list_cases(s.admin, status="open", priority="low")) == {
        s.other.id
    }
    assert _ids(s.cases.list_cases(
        s.admin, status="open", priority="high", assignee_id=s.investigator.id
    )) == {s.case.id}
    assert _ids(s.cases.list_cases(s.investigator)) == {s.case.id, s.hold.id}
    assert _ids(s.cases.list_cases(s.outsider)) == {s.other.id}
    assert s.cases.list_cases(s.reader) == []


# ------------------------------------------------------------- archive/restore
def test_archive_preserves_the_entire_case_graph_and_records_reason(lifecycle):
    s = lifecycle
    assert s.cases.archive_case(s.case.id, s.admin, "  Lifecycle test  ")
    s.session.commit()
    s.session.expire_all()

    stored = s.session.get(Case, s.case.id)
    assert stored.archived_at is not None
    assert stored.archived_by_id == s.admin.id
    assert stored.archive_reason == "Lifecycle test"
    assert s.session.get(Evidence, s.evidence.id).case_id == s.case.id
    assert s.session.get(EvidenceHash, s.reference_hash.id).evidence_id == s.evidence.id
    assert s.session.get(CustodyEvent, s.custody.id).evidence_id == s.evidence.id
    assert s.session.get(ExaminationJob, s.exam.id).case_id == s.case.id
    assert s.session.get(Finding, s.finding.id).case_id == s.case.id
    assert s.session.get(Report, s.report.id).case_id == s.case.id
    assert s.session.get(AnalysisJob, s.analysis.id).case_id == s.case.id
    assert s.session.get(Artifact, s.artifact.id).case_id == s.case.id

    events = s.session.execute(
        select(AuditEvent).where(
            AuditEvent.case_id == s.case.id, AuditEvent.action == "archive"
        )
    ).scalars().all()
    assert len(events) == 1
    assert events[0].user_id == s.admin.id
    assert "Lifecycle test" in (events[0].details_json or "")


def test_archived_cases_are_hidden_from_normal_lists(lifecycle):
    s = lifecycle
    assert s.archived.id not in _ids(s.cases.list_cases(s.admin))
    assert s.archived.id not in _ids(s.auth.get_user_cases(s.investigator))
    assert _ids(s.cases.list_archived_cases(s.admin)) == {s.archived.id}
    assert _ids(s.cases.list_cases(s.admin, include_archived=True)) == {
        s.case.id, s.other.id, s.hold.id, s.archived.id,
    }
    with pytest.raises(PermissionError):
        s.cases.list_archived_cases(s.investigator)
    with pytest.raises(PermissionError):
        s.cases.list_cases(s.investigator, include_archived=True)


def test_archive_restore_and_repeat_actions_are_idempotent(lifecycle):
    s = lifecycle
    case_id = s.case.id
    assert s.cases.archive_case(case_id, s.admin, "first")
    assert not s.cases.archive_case(case_id, s.admin, "ignored duplicate")
    assert s.cases.restore_case(case_id, s.admin)
    assert not s.cases.restore_case(case_id, s.admin)
    s.session.commit()

    events = s.session.execute(
        select(AuditEvent).where(AuditEvent.case_id == case_id)
        .order_by(AuditEvent.id)
    ).scalars().all()
    assert [event.action for event in events] == ["archive", "restore"]


def test_archive_and_restore_persist_across_sessions(lifecycle):
    s = lifecycle
    case_id = s.case.id
    assert s.cases.archive_case(case_id, s.admin, "cross session")
    s.session.commit()

    with Session(s.engine) as second:
        stored = second.get(Case, case_id)
        assert stored.archived_at is not None
        assert stored.archive_reason == "cross session"
        admin = second.get(User, s.admin.id)
        assert second.get(Case, case_id) is not None
        assert CaseService(second).restore_case(case_id, admin)
        assert second.get(Case, case_id).archived_at is None
        second.commit()

    with Session(s.engine) as third:
        stored = third.get(Case, case_id)
        assert stored.archived_at is None
        assert stored.archived_by_id is None
        assert stored.archive_reason is None
        assert len(third.execute(
            select(AuditEvent).where(AuditEvent.case_id == case_id)
        ).scalars().all()) == 2


def test_archive_restore_require_persisted_active_admin(lifecycle):
    s = lifecycle
    for actor in (None, s.investigator, s.outsider, s.reader, s.inactive,
                  _forged(s.reader)):
        with pytest.raises(PermissionError):
            s.cases.archive_case(s.case.id, actor)
        with pytest.raises(PermissionError):
            s.cases.restore_case(s.archived.id, actor)
    assert s.session.get(Case, s.case.id).archived_at is None
    assert s.session.get(Case, s.archived.id).archived_at is not None


def test_permanent_case_deletion_is_disabled_for_every_actor(lifecycle):
    s = lifecycle
    # delete_case deliberately accepts no actor at all: no caller, active or
    # archived, can reach a destructive ordinary-case deletion through it.
    for case_id in (s.case.id, s.archived.id):
        for _actor in (None, s.admin, s.investigator, s.outsider, s.reader):
            with pytest.raises(PermissionError, match="disabled"):
                s.cases.delete_case(case_id)
    s.session.expire_all()
    assert s.session.get(Case, s.case.id) is not None
    assert s.session.get(Case, s.archived.id) is not None
    assert s.session.get(Evidence, s.evidence.id) is not None


# ------------------------------------------------------- archived-case mutability
def test_case_service_denies_every_edit_on_an_archived_case(lifecycle):
    s = lifecycle
    assert s.cases.archive_case(s.case.id, s.admin)
    before = s.session.get(Case, s.case.id)
    original = (before.title, before.description, before.objective,
                before.priority, before.status, before.assignee_id)

    edits = (
        {"title": "Nope"},
        {"description": "Nope"},
        {"objective": "Nope"},
        {"priority": "critical"},
        {"status": "closed"},
        {"assignee_id": s.admin.id},
    )
    for kwargs in edits:
        with pytest.raises(PermissionError, match="read-only"):
            s.cases.update_case(s.case.id, actor=s.admin, **kwargs)
        with pytest.raises(PermissionError, match="read-only"):
            s.cases.update_case(s.case.id, **kwargs)

    s.session.expire_all()
    stored = s.session.get(Case, s.case.id)
    assert (stored.title, stored.description, stored.objective,
            stored.priority, stored.status, stored.assignee_id) == original
    assert stored.archived_at is not None


def test_case_service_denies_reads_and_allows_edit_only_after_restore(lifecycle):
    s = lifecycle
    assert s.cases.archive_case(s.case.id, s.admin)
    for actor in (s.admin, s.investigator):
        with pytest.raises(PermissionError):
            s.cases.get_case_by_id(s.case.id, actor=actor)
        with pytest.raises(PermissionError):
            s.cases.get_case_by_case_id("LC-MAIN-0001", actor=actor)
        with pytest.raises(PermissionError):
            s.cases.get_case_overview(s.case.id, actor=actor)

    assert s.cases.restore_case(s.case.id, s.admin)
    assert s.cases.get_case_by_id(s.case.id, actor=s.investigator).id == s.case.id
    assert s.cases.update_case(
        s.case.id, title="Editable again", actor=s.investigator
    ).title == "Editable again"


def test_auth_service_denies_access_and_write_on_archived_cases(lifecycle):
    s = lifecycle
    for actor in (s.admin, s.investigator, s.outsider, s.reader, s.inactive):
        assert not s.auth.user_can_access_case(actor, s.archived.id)
        assert not s.auth.user_can_modify_case(actor, s.archived.id)
        assert not s.auth.user_can_write_case(actor, s.archived.id)
        with pytest.raises(PermissionError):
            s.auth.require_case_access(actor, s.archived.id)
        with pytest.raises(PermissionError):
            s.auth.require_case_access(actor, s.archived.id, write=True)
    assert s.archived.id not in _ids(s.auth.get_user_cases(s.admin))


def test_evidence_service_denies_mutations_on_archived_case(lifecycle):
    s = lifecycle
    svc = s.evidence_service
    assert s.cases.archive_case(s.case.id, s.admin)

    denied = (
        lambda: svc.register_evidence(
            s.case.id, "New item", str(s.tmp_path / "missing-source.img"),
            registered_by=s.investigator,
        ),
        lambda: svc.remove_evidence(s.evidence.id, s.investigator, "reason"),
        lambda: svc.return_evidence(s.removed_evidence.id, s.investigator),
        lambda: svc.archive_evidence(s.evidence.id, s.investigator),
        lambda: svc.restore_evidence(s.archived_evidence.id, s.investigator),
        lambda: svc.update_details(s.evidence.id, "Renamed", "desc", s.investigator),
        lambda: svc.set_reference_hash(
            s.evidence.id, HashAlgorithm.SHA256, "cd" * 32, s.investigator
        ),
        lambda: svc.delete_evidence(
            s.evidence.id, s.investigator, delete_files=False
        ),
    )
    for mutation in denied:
        with pytest.raises(PermissionError):
            mutation()

    s.session.expire_all()
    assert s.session.get(Evidence, s.evidence.id).name == "Synthetic image"
    assert s.session.get(Evidence, s.evidence.id).removed_at is None
    assert s.session.get(Evidence, s.removed_evidence.id).removed_at is not None
    assert s.session.get(Evidence, s.archived_evidence.id).status == EvidenceStatus.ARCHIVED
    assert len(s.session.execute(select(Evidence)).scalars().all()) == 3


def test_examination_service_denies_mutations_on_archived_case(lifecycle):
    s = lifecycle
    svc = s.exams
    assert s.cases.archive_case(s.case.id, s.admin)

    with pytest.raises(PermissionError):
        svc.create_job(
            s.case.id, s.evidence.id, ExaminationOperation.FILE_TRAVERSAL,
            created_by=s.investigator,
        )
    with pytest.raises(PermissionError):
        svc.cancel_job(s.exam.id)
    with pytest.raises(PermissionError):
        svc.delete_job(s.exam.id, s.investigator)

    s.session.expire_all()
    stored = s.session.get(ExaminationJob, s.exam.id)
    assert stored is not None
    assert stored.status == JobStatus.PENDING
    assert len(svc.list_jobs(s.case.id)) == 1


def test_finding_service_denies_mutations_on_archived_case(lifecycle):
    s = lifecycle
    svc = s.findings
    assert s.cases.archive_case(s.case.id, s.admin)

    with pytest.raises(PermissionError):
        svc.create_finding(s.case.id, "Bypass", "Bypass", s.investigator)
    with pytest.raises(PermissionError):
        svc.update_finding(s.finding.id, title="Bypass", updated_by=s.investigator)
    with pytest.raises(PermissionError):
        svc.verify_finding(s.finding.id, s.investigator)
    with pytest.raises(PermissionError):
        svc.reject_finding(s.finding.id, s.investigator)
    with pytest.raises(PermissionError):
        svc.delete_finding(s.finding.id, s.investigator)

    s.session.expire_all()
    stored = s.session.get(Finding, s.finding.id)
    assert stored is not None
    assert (stored.title, stored.status) == ("Synthetic finding", FindingStatus.DRAFT)


def test_report_service_denies_generation_on_archived_case(lifecycle):
    s = lifecycle
    assert s.cases.archive_case(s.case.id, s.admin)
    with pytest.raises(PermissionError):
        s.reports.generate_report(
            s.case.id, "Bypass report", generated_by=s.investigator
        )
    assert len(s.reports.list_reports(s.case.id)) == 1


def test_analysis_service_denies_mutations_on_archived_case(lifecycle):
    s = lifecycle
    svc = s.analysis_service
    assert s.cases.archive_case(s.case.id, s.admin)

    with pytest.raises(PermissionError):
        svc.enqueue_for_examination(
            s.case.id, s.evidence.id, s.exam.id, created_by=s.investigator
        )
    with pytest.raises(PermissionError):
        svc.enqueue_missing(s.case.id, created_by=s.investigator)
    with pytest.raises(PermissionError):
        svc.cancel(s.analysis.id, s.case.id, s.investigator)
    with pytest.raises(PermissionError):
        svc.retry(s.analysis.id, s.case.id, s.investigator)

    s.session.expire_all()
    stored = s.session.get(AnalysisJob, s.analysis.id)
    assert stored is not None
    assert stored.status == AnalysisJobStatus.PENDING
    assert len(svc.list_jobs(s.case.id)) == 1


# ------------------------------------------------- archived-case write denials
def test_gap_evidence_status_update_is_not_archived_guarded(lifecycle):
    s = lifecycle
    assert s.cases.archive_case(s.case.id, s.admin)
    with pytest.raises(PermissionError):
        s.evidence_service.update_evidence_status(
            s.evidence.id, EvidenceStatus.INTEGRITY_FAILED
        )


def test_gap_evidence_integrity_verification_is_not_archived_guarded(lifecycle):
    s = lifecycle
    assert s.cases.archive_case(s.case.id, s.admin)
    with pytest.raises(PermissionError):
        s.evidence_service.verify_integrity(s.evidence.id, s.investigator)


def test_gap_report_delete_is_not_archived_guarded(lifecycle):
    s = lifecycle
    assert s.cases.archive_case(s.case.id, s.admin)
    with pytest.raises(PermissionError):
        s.reports.delete_report(s.report.id)


def test_gap_artifact_delete_is_not_archived_guarded(lifecycle):
    s = lifecycle
    assert s.cases.archive_case(s.case.id, s.admin)
    with pytest.raises(PermissionError):
        s.search.delete_artifact(s.case.id, s.artifact.id, s.investigator)
