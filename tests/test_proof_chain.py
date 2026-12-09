"""The chain of proof: file, examination, evidence, and the findings page around it."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton

from app.examination.models import ExaminationJob, ExaminationOperation, JobStatus
from app.findings.models import FindingStatus
from app.findings.service import FindingService

WHEN = datetime(2026, 3, 14, 2, 10, tzinfo=UTC)


@pytest.fixture
def made(case_factory):
    factory = case_factory()
    factory.service = FindingService(factory.session)
    factory.finding = factory.service.create_finding(factory.case.id, "Title", "Body", factory.user)

    def job(evidence, ref):
        return factory._add(ExaminationJob(
            job_id=ref, case_id=factory.case.id, evidence_id=evidence.id,
            operation=next(iter(ExaminationOperation)), status=JobStatus.COMPLETED,
            completed_at=WHEN, created_by_id=factory.user.id,
        ))

    def link(artifact, relevance="supports"):
        factory.service.link_artifact(
            factory.finding.id, artifact.id, relevance, actor=factory.user)
        factory.session.commit()
        return artifact

    factory.job, factory.link = job, link
    return factory


def text_of(widget) -> str:
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


def shown(qt_app, made):
    from app.ui.proof_chain import ProofChain

    chain = ProofChain()
    chain.set_groups(made.service.proof_chain(made.finding.id))
    return chain


def test_files_group_by_examination_and_evidence(made):
    evidence = made.evidence()
    first, second = made.job(evidence, "EXM-A"), made.job(evidence, "EXM-B")
    made.link(made.artifact(evidence, "a.txt", job=first))
    made.link(made.artifact(evidence, "b.txt", job=first))
    made.link(made.artifact(evidence, "c.txt", job=second))

    groups = made.service.proof_chain(made.finding.id)

    assert [[f.label for f in group.files] for group in groups] == [["a.txt", "b.txt"], ["c.txt"]]
    assert "EXM-A" in groups[0].examination
    assert "EXM-B" in groups[1].examination


def test_each_file_shows_its_facts(qt_app, made):
    evidence = made.evidence()
    artifact = made.artifact(evidence, "a.txt", text="Beacon check-in", modified=WHEN)
    artifact.content_hash = "ab" * 32
    made.link(artifact, "contradicts")
    made.link(made.artifact(evidence, "b.txt"))

    chain = shown(qt_app, made)
    text = text_of(chain)

    assert artifact.artifact_id in text
    assert "Beacon check-in" in text
    assert "SHA-256 abababab…abababab" in text
    assert "SHA-256 not recorded" in text
    assert "Modified 14 Mar 2026" in text
    assert "No date" in text
    assert "Contradicts" in text
    assert "Supports" in text
    assert any(label.toolTip().count("ab" * 32) for label in chain.findChildren(QLabel))


def test_open_and_unlink_name_the_file(qt_app, made):
    artifact = made.link(made.artifact(made.evidence(), "a.txt"))
    chain = shown(qt_app, made)
    asked = []
    chain.open_requested.connect(lambda key: asked.append(("open", key)))
    chain.unlink_requested.connect(lambda key: asked.append(("unlink", key)))

    buttons = {button.text(): button for button in chain.findChildren(QPushButton)}
    buttons["Open"].click()
    buttons["Unlink"].click()

    assert asked == [("open", artifact.id), ("unlink", artifact.id)]


def test_a_missing_examination_is_shown_as_missing(qt_app, made):
    made.link(made.artifact(made.evidence(), "a.txt"))

    assert "Examination record missing" in text_of(shown(qt_app, made))


def test_unavailable_evidence_says_so(qt_app, made):
    artifact = made.link(made.artifact(made.evidence(), "a.txt"))
    artifact.evidence_id = 999
    made.session.commit()
    made.session.expire_all()

    group = made.service.proof_chain(made.finding.id)[0]

    assert group.evidence is None
    assert group.hash_state is None
    assert "Evidence unavailable" in text_of(shown(qt_app, made))


def test_evidence_shows_the_seal_words_and_removal(qt_app, made):
    from app.evidence.service import EvidenceService, HashState, SealState

    evidence = made.evidence()
    made.link(made.artifact(evidence, "a.txt"))
    expected = EvidenceService(made.session).hash_state(evidence)
    assert expected is HashState.UNVERIFIED
    assert SealState(expected, unverified=1).text in text_of(shown(qt_app, made))

    evidence.removed_at = WHEN
    made.session.commit()

    assert "(removed from case)" in text_of(shown(qt_app, made))


def test_hash_state_is_computed_once_per_evidence_item(made, monkeypatch):
    from app.evidence.service import EvidenceService, HashState

    evidence = made.evidence()
    made.link(made.artifact(evidence, "a.txt", job=made.job(evidence, "EXM-A")))
    made.link(made.artifact(evidence, "b.txt", job=made.job(evidence, "EXM-B")))
    calls = []
    monkeypatch.setattr(
        EvidenceService, "hash_state",
        lambda self, item: calls.append(item.id) or HashState.MATCHES)

    assert len(made.service.proof_chain(made.finding.id)) == 2
    assert calls == [evidence.id]


def test_a_finding_with_no_files_says_to_link_one(qt_app, made):
    assert "Link file" in text_of(shown(qt_app, made))


def test_a_markup_file_name_is_shown_literally(qt_app, made):
    made.link(made.artifact(made.evidence(), "<img src=x>", text="<b>bold</b>"))
    chain = shown(qt_app, made)

    assert "<img src=x>" in text_of(chain)
    for label in chain.findChildren(QLabel):
        if "<" in label.text():
            assert label.textFormat() == Qt.TextFormat.PlainText


@pytest.fixture
def page(qt_app, made):
    from app.ui.base import CaseContext
    from app.ui.pages.findings_page import FindingsPage

    nav = SimpleNamespace(get_current_user=lambda: made.user, opened=[])
    nav.open_artifact = nav.opened.append
    page = FindingsPage(nav=nav)
    page.set_finding_service(made.service)
    page.set_case_context(CaseContext(
        made.case.id, made.case.case_id, made.case.title, "open", "medium", "x"))
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.show()
    yield page
    page.close()


def test_the_list_has_both_filters_and_sentence_case_status_words(page):
    assert [page.status_filter.itemText(i) for i in range(page.status_filter.count())][1:] == [
        "Draft", "Under review", "Verified", "Rejected"]
    assert page.origin_filter.count() == 3
    assert page.table_model.item(0, 2).text() == "Draft"
    assert [c for c in range(7) if not page.table_view.isColumnHidden(c)] == [1]
    assert page.new_btn.text() == "New finding"


def test_buttons_and_the_more_menu(page):
    pane = page.detail_pane
    page.table_view.clearSelection()  # the page opens on the first finding
    buttons = (pane.review_btn, pane.verify_btn, pane.reject_btn, pane.edit_btn)
    assert [b.text() for b in buttons] == [
        "Mark under review", "Mark verified", "Reject", "Edit"]
    assert [a.text() for a in pane.more_btn.menu().actions() if not a.isSeparator()] == [
        "Link file…", "Remove source…", "New identity hypothesis…", "AI suggestions"]
    # Making a hypothesis needs no selected finding; changing sources does.
    assert pane.more_btn.isEnabled()
    assert pane.identity_action.isEnabled()
    assert not pane.link_action.isEnabled()


def test_selecting_a_finding_fills_the_chain_and_marks_its_files(page, made):
    artifact = made.link(made.artifact(made.evidence(), "a.txt"))
    page.refresh()
    page.table_view.selectRow(0)

    assert "a.txt" in text_of(page.proof_chain)
    assert page.shown_source_ids == {artifact.id}
    next(b for b in page.proof_chain.findChildren(QPushButton) if b.text() == "Open").click()
    assert page.nav.opened == [artifact.id]


@pytest.mark.parametrize("confirmed", [False, True])
def test_unlinking_from_the_chain_asks_first(page, made, monkeypatch, confirmed):
    from PySide6.QtWidgets import QMessageBox

    made.link(made.artifact(made.evidence(), "a.txt"))
    made.service.verify_finding(made.finding.id, made.user)
    made.session.commit()
    page.refresh()
    page.table_view.selectRow(0)
    answer = QMessageBox.StandardButton.Yes if confirmed else QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: answer)

    next(b for b in page.proof_chain.findChildren(QPushButton) if b.text() == "Unlink").click()

    assert len(made.service.get_finding_artifacts(made.finding.id)) == (0 if confirmed else 1)
    assert made.finding.status == (FindingStatus.DRAFT if confirmed else FindingStatus.VERIFIED)


@pytest.mark.parametrize(("width", "orientation"), [
    (1280, Qt.Orientation.Horizontal), (940, Qt.Orientation.Vertical)])
def test_a_narrow_page_puts_the_chain_below_the_detail(qt_app, page, width, orientation):
    page.resize(width, 700)
    qt_app.processEvents()

    assert page.proof_splitter.orientation() == orientation
    assert page.width() == width  # nothing forces the page wider


@pytest.mark.parametrize("width", [1280, 940])
def test_the_review_buttons_stay_in_view_on_a_short_window(qt_app, page, width):
    page.resize(width, 540)
    page.table_view.selectRow(0)
    qt_app.processEvents()

    pane = page.detail_pane
    for button in (pane.review_btn, pane.verify_btn, pane.edit_btn, pane.reject_btn):
        assert not button.visibleRegion().isEmpty(), button.text()


def test_stacked_the_detail_keeps_room_to_read(qt_app, page):
    page.resize(940, 540)
    page.table_view.selectRow(0)
    qt_app.processEvents()

    assert page.detail_scroll.height() >= 180
