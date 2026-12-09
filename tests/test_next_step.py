"""The next step asks only for work that can be done, and says which part it is."""
from __future__ import annotations

from datetime import datetime

from app.analysis.models import AnalysisJob, AnalysisJobStatus
from app.artifacts.models import IndexStatus
from app.audit.models import AuditEvent
from app.cases.service import CaseService
from app.evidence.models import EvidenceHash, EvidenceStatus, HashAlgorithm
from app.examination.models import ExaminationJob, ExaminationOperation, JobStatus
from app.findings.models import Finding, FindingStatus
from app.reports.models import Report, ReportStatus


def _step(factory) -> dict:
    return CaseService(factory.session).get_case_overview(factory.case.id)["next_action"]


def _named(step: dict) -> tuple[str, str, str]:
    return step["title"], step["key"], step["part"]


def _verified(factory, status=None):
    evidence = factory.evidence(status=status or EvidenceStatus.INTEGRITY_VERIFIED)
    factory._add(EvidenceHash(
        evidence_id=evidence.id, hash_value="a" * 64, match_result=True,
        algorithm=HashAlgorithm.SHA256, calculated_by_id=factory.user.id,
    ))
    return evidence


def _exam(factory, evidence, status=JobStatus.COMPLETED):
    return factory._add(ExaminationJob(
        job_id=f"JOB-{factory._next()}", case_id=factory.case.id, evidence_id=evidence.id,
        operation=list(ExaminationOperation)[0], status=status, created_by_id=factory.user.id,
    ))


def _analysis(factory, evidence, job):
    factory._add(AnalysisJob(
        job_id=f"ANL-{factory._next()}", case_id=factory.case.id, evidence_id=evidence.id,
        examination_job_id=job.id, status=AnalysisJobStatus.COMPLETED,
    ))


def _processed(factory, text="meeting notes"):
    """Evidence verified, examined, indexed and analysed."""
    evidence = _verified(factory)
    job = _exam(factory, evidence)
    artifact = factory.artifact(evidence, "notes.txt", text, job=job)
    artifact.index_status = IndexStatus.INDEXED
    factory.session.commit()
    _analysis(factory, evidence, job)
    return evidence


def _finding(factory, status):
    factory._add(Finding(
        finding_id=f"FND-{factory._next()}", case_id=factory.case.id, title="t",
        description="d", status=status, created_by_id=factory.user.id,
    ))


def _report(factory, when):
    factory._add(Report(
        report_id=f"RPT-{factory._next()}", case_id=factory.case.id, title="r",
        status=ReportStatus.COMPLETED, completed_at=when,
        generated_by_id=factory.user.id,
    ))


def _finding_event(factory, when):
    factory._add(AuditEvent(
        event_id=f"AUD-{factory._next()}", case_id=factory.case.id, event_type="finding",
        action="update", result="success", timestamp=when,
    ))


def test_evidence_actions_belong_to_the_evidence_part(case_factory):
    case_factory = case_factory()
    assert _named(_step(case_factory)) == ("Register evidence", "evidence", "evidence")
    evidence = case_factory.evidence()
    assert _named(_step(case_factory)) == ("Verify evidence integrity", "evidence", "evidence")
    evidence.status = EvidenceStatus.INTEGRITY_FAILED
    case_factory.session.commit()
    assert _named(_step(case_factory)) == ("Resolve integrity issues", "evidence", "evidence")


def test_examination_actions_belong_to_the_examine_part(case_factory):
    case_factory = case_factory()
    evidence = _verified(case_factory)
    assert _named(_step(case_factory)) == ("Examine remaining evidence", "examination", "examine")
    job = _exam(case_factory, evidence, JobStatus.FAILED)
    assert _named(_step(case_factory)) == ("Review failed examinations", "examination", "examine")
    job.status = JobStatus.COMPLETED
    case_factory.session.commit()
    assert _named(_step(case_factory)) == ("Review extraction results", "examination", "examine")


def test_indexing_and_analysis_belong_to_the_index_part(case_factory):
    case_factory = case_factory()
    evidence = _verified(case_factory)
    job = _exam(case_factory, evidence)
    artifact = case_factory.artifact(evidence, "a.txt", "words", job=job)
    assert _named(_step(case_factory)) == ("Index extracted text", "artifacts", "index")
    artifact.index_status = IndexStatus.INDEXED
    case_factory.session.commit()
    assert _named(_step(case_factory)) == ("Review entity analysis", "entities", "index")


def test_findings_then_report(case_factory):
    case_factory = case_factory()
    _processed(case_factory)
    assert _named(_step(case_factory)) == ("Record findings", "findings", "findings")
    _finding(case_factory, FindingStatus.DRAFT)
    assert _named(_step(case_factory)) == ("Review case findings", "findings", "findings")
    case_factory.session.query(Finding).update({"status": FindingStatus.VERIFIED})
    case_factory.session.commit()
    assert _named(_step(case_factory)) == ("Generate a case report", "reports", "report")


def test_archived_evidence_is_not_awaiting_examination(case_factory):
    case_factory = case_factory()
    _processed(case_factory)
    archived = _verified(case_factory, EvidenceStatus.ARCHIVED)
    _exam(case_factory, archived, JobStatus.FAILED)
    overview = CaseService(case_factory.session).get_case_overview(case_factory.case.id)
    assert overview["next_action"]["part"] == "findings"
    assert overview["workflow"]["examination"]["value"] == "1/1"
    assert overview["workflow"]["examination"]["status"] == "complete"


def test_blank_text_does_not_ask_for_indexing(case_factory):
    case_factory = case_factory()
    evidence = _processed(case_factory)
    case_factory.artifact(evidence, "blank.txt", "  \r\n\t \n")
    assert _step(case_factory)["title"] == "Record findings"


def test_a_report_newer_than_the_findings_closes_the_case_work(case_factory):
    case_factory = case_factory()
    _processed(case_factory)
    _finding(case_factory, FindingStatus.VERIFIED)
    _finding_event(case_factory, datetime(2026, 1, 1, 10, 0))
    _report(case_factory, datetime(2026, 1, 1, 11, 0))
    step = _step(case_factory)
    assert (step["title"], step["part"]) == ("Case is up to date", "done")

    _finding_event(case_factory, datetime(2026, 1, 1, 12, 0))
    assert _named(_step(case_factory)) == ("Generate a case report", "reports", "report")


def test_an_integrity_failure_beats_every_later_action(case_factory):
    case_factory = case_factory()
    _processed(case_factory)
    _finding(case_factory, FindingStatus.VERIFIED)
    _report(case_factory, datetime(2026, 1, 1, 11, 0))
    case_factory.evidence(status=EvidenceStatus.INTEGRITY_FAILED)
    assert _named(_step(case_factory)) == ("Resolve integrity issues", "evidence", "evidence")


def test_more_actions_lists_other_work_that_can_be_done_now(case_factory):
    """Findings can be reviewed while evidence is still waiting for its check."""
    case_factory = case_factory()
    case_factory.evidence(status=EvidenceStatus.REGISTERED)
    _finding(case_factory, FindingStatus.DRAFT)
    overview = CaseService(case_factory.session).get_case_overview(case_factory.case.id)

    assert overview["next_action"]["title"] == "Verify evidence integrity"
    assert [a["title"] for a in overview["more_actions"]] == ["Review case findings"]


def test_more_actions_is_empty_when_there_is_only_one_thing_to_do(case_factory):
    case_factory = case_factory()
    overview = CaseService(case_factory.session).get_case_overview(case_factory.case.id)
    assert overview["more_actions"] == []
