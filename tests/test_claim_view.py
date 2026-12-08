"""Ask AI: each claim is ticked against its source before it can become a finding."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QMessageBox, QPushButton
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.artifacts.models import EntityType
from app.auth.models import User, UserRole
from app.findings.models import Finding, FindingArtifactLink
from app.ui.claim_view import ClaimAnswerView, SourceCard
from app.ui.markdown import MarkdownView
from app.ui.pages.ai_analysis_page import AIAnalysisPage

ANSWER = (
    "A check-in is recorded every 300 seconds [Source 1]. "
    "The firewall blocked it [Source 2]. "
    "A note calls it the server [Source 3]. "
    "Nothing else is known."
)
QUESTION = "Which files mention 10.0.4.17?"


def cite(number, artifact_db_id=None, name="a.txt", **extra):
    return {
        "source_number": number, "db_id": artifact_db_id, "artifact_id": f"ART-{number}",
        "name": name, "snippet": f"passage {number}", "time": "2026-03-14T02:10:00+00:00",
        **extra,
    }


def texts(widget):
    return [label.text() for label in widget.findChildren(QLabel)]


def joined(widget):
    return "\n".join(texts(widget))


def boxes(widget):
    return widget.findChildren(QCheckBox)


@pytest.fixture
def sources():
    return [cite(1), cite(2), cite(3)]


def test_claim_rows_have_named_tick_boxes_and_unsourced_rows_none(qt_app, sources):
    view = ClaimAnswerView(ANSWER, sources)
    assert len(boxes(view)) == 3
    assert "every 300 seconds" in boxes(view)[0].accessibleName()
    assert "Nothing else is known." in joined(view)
    assert "no source" in texts(view)
    view.deleteLater()


def test_banner_counter_and_session_note(qt_app, sources):
    view = ClaimAnswerView(ANSWER, sources)
    assert "AI wrote this. Check each claim." in texts(view)
    assert "0 of 3 checked" in texts(view)
    assert any("only for this session" in text for text in texts(view))
    changed = []
    view.ticks_changed.connect(lambda: changed.append(True))
    boxes(view)[0].setChecked(True)
    assert "1 of 3 checked" in texts(view)
    assert changed == [True]
    assert [part.sources for part in view.ticked()] == [(1,)]
    view.deleteLater()


def test_answer_without_claims_renders_whole(qt_app):
    plain = ClaimAnswerView("It was not found.\nNothing else.", [cite(1)])
    assert "It was not found.\nNothing else." in texts(plain)
    assert boxes(plain) == []
    rich = ClaimAnswerView("## Report\n\nNothing found.", [cite(1)])
    assert rich.findChildren(MarkdownView)
    plain.deleteLater()
    rich.deleteLater()


def test_reports_how_many_sources_were_used(qt_app):
    view = ClaimAnswerView(ANSWER, [cite(1), cite(2)], retrieved=4)
    assert "Used 2 of 4 sources" in texts(view)
    all_used = ClaimAnswerView(ANSWER, [cite(1), cite(2)], retrieved=2)
    assert not any(text.startswith("Used ") for text in texts(all_used))
    view.deleteLater()
    all_used.deleteLater()


def test_markup_in_an_answer_stays_literal(qt_app):
    view = ClaimAnswerView("Saw <img src=x> in the log [Source 1].", [cite(1)])
    label = next(w for w in view.findChildren(QLabel) if "<img src=x>" in w.text())
    assert label.textFormat() == Qt.TextFormat.PlainText
    view.deleteLater()


def test_an_unknown_source_label_stays_visible(qt_app):
    view = ClaimAnswerView("One [Source 1]. Two [Source 9].", [cite(1)])
    assert "Two [Source 9]." in texts(view)
    view.deleteLater()


def test_source_card_shows_its_file_and_opens_it(qt_app):
    card = SourceCard(cite(2, artifact_db_id=41, name="<b>block.log</b>"))
    shown = joined(card)
    assert "2" in texts(card)
    assert "<b>block.log</b>" in shown
    assert "passage 2" in shown
    assert "14 Mar" in shown or "2026-03-14" in shown
    opened = []
    card.opened.connect(opened.append)
    next(b for b in card.findChildren(QPushButton) if b.text() == "Open file").click()
    assert opened == [41]
    card.deleteLater()


# ---------------------------------------------------------------- the page

@pytest.fixture
def case(case_factory, monkeypatch):
    factory = case_factory()
    disk = factory.evidence("disk.dd")
    factory.files = [factory.artifact(disk, name, "10.0.4.17") for name in
                     ("beacon.txt", "block.log", "notes.txt")]
    for artifact in factory.files:
        factory.entity(artifact, EntityType.IP_ADDRESS, "10.0.4.17")
    factory.session.commit()
    bind = factory.session.get_bind()
    monkeypatch.setattr(
        "app.db.session.get_session_factory",
        lambda: lambda: Session(bind, expire_on_commit=False),
    )
    monkeypatch.setattr(AIAnalysisPage, "_refresh_models", lambda self: None)
    monkeypatch.setattr(AIAnalysisPage, "_refresh_status", lambda self: None)
    factory.messages = []
    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(
            QMessageBox, kind,
            lambda *args, **kwargs: factory.messages.append(args[2]),
        )
    return factory


def citations_for(case):
    return [cite(n, a.id, a.name) for n, a in enumerate(case.files, 1)]


def make_page(case, user=None):
    page = AIAnalysisPage(nav=SimpleNamespace(get_current_user=lambda: user or case.user))
    page.set_case_context(SimpleNamespace(
        case_id=case.case.id, case_id_str=case.case.case_id, title=case.case.title,
    ))
    return page


def answer(page, case, *, mode="analysis", text=ANSWER, citations=None, retrieved=None):
    page._active_request = 1
    cites = citations_for(case) if citations is None else citations
    page._on_answer({
        "token": 1, "answer": text, "mode": mode, "question": QUESTION,
        "case_id": case.case.id, "model": "phi3:mini",
        "citations": [] if mode == "conversation" else cites,
        "sources_retrieved": len(cites) if retrieved is None else retrieved,
    })


def findings(case):
    case.session.rollback()
    return list(case.session.scalars(select(Finding)))


def linked(case):
    return sorted(link.artifact_id for link in case.session.scalars(select(FindingArtifactLink)))


def test_save_is_offered_only_for_ticks_not_yet_saved(qt_app, case):
    page = make_page(case)
    answer(page, case)
    view = page._answer_view
    assert not page.save_finding_btn.isEnabled()
    boxes(view)[0].setChecked(True)
    assert page.save_finding_btn.isEnabled()
    page.save_finding_btn.click()
    assert len(findings(case)) == 1
    assert not page.save_finding_btn.isEnabled()
    boxes(view)[1].setChecked(True)
    assert page.save_finding_btn.isEnabled()
    page.deleteLater()


def test_saving_ticked_claims_keeps_only_their_sources(qt_app, case):
    page = make_page(case)
    answer(page, case)
    boxes(page._answer_view)[0].setChecked(True)
    boxes(page._answer_view)[2].setChecked(True)
    page._save_checked_claims()
    (finding,) = findings(case)
    assert finding.title == QUESTION
    assert finding.description == (
        "A check-in is recorded every 300 seconds [Source 1].\n"
        "A note calls it the server [Source 3]."
    )
    assert finding.conclusion.startswith("AI-assisted draft.")
    assert finding.ai_answer == ANSWER
    assert finding.ai_model == "phi3:mini"
    stored = finding.ai_citations_json
    assert "ART-1" in stored
    assert "ART-3" in stored
    assert "ART-2" not in stored
    assert linked(case) == sorted([case.files[0].id, case.files[2].id])
    page.deleteLater()


def test_whole_answer_stays_in_the_menu(qt_app, case):
    page = make_page(case)
    answer(page, case)
    action = next(a for a in page.more_btn.menu().actions()
                  if a.text() == "Save whole answer as draft finding")
    action.trigger()
    (finding,) = findings(case)
    assert finding.description == ANSWER
    assert len(linked(case)) == 3
    page.deleteLater()


def test_read_only_user_writes_nothing(qt_app, case):
    reader = User(username="reader", email="r@example.test", password_hash="x",
                  full_name="Reader", role=UserRole.READ_ONLY)
    case.session.add(reader)
    case.session.commit()
    page = make_page(case, reader)
    answer(page, case)
    boxes(page._answer_view)[0].setChecked(True)
    assert not page.save_finding_btn.isEnabled()
    page._save_checked_claims()
    assert findings(case) == []
    assert any("Read-only" in message for message in case.messages)
    page.deleteLater()


def test_reloaded_conversation_starts_unticked_and_can_be_saved(qt_app, case):
    first = make_page(case)
    first._save_chat_message("user", QUESTION, mode="analysis")
    answer(first, case)
    boxes(first._answer_view)[0].setChecked(True)
    first.deleteLater()

    page = make_page(case)
    view = page._answer_view
    assert [box.isChecked() for box in boxes(view)] == [False, False, False]
    boxes(view)[1].setChecked(True)
    page._save_checked_claims()
    (finding,) = findings(case)
    assert finding.title == QUESTION
    assert finding.ai_model == "phi3:mini"
    assert linked(case) == [case.files[1].id]
    page.deleteLater()


def test_a_newer_answer_closes_the_older_ticks(qt_app, case):
    page = make_page(case)
    answer(page, case)
    older = page._answer_view
    answer(page, case)
    assert not any(box.isEnabled() for box in boxes(older))
    assert all(box.isEnabled() for box in boxes(page._answer_view))
    assert older.parent() is not None  # still in the transcript
    page.deleteLater()


def test_general_chat_has_no_boxes_and_says_so(qt_app, case):
    page = make_page(case)
    answer(page, case, mode="conversation", text="Hello [Source 1].")
    assert boxes(page.chat_container) == []
    assert any("did not use case files" in text for text in texts(page.chat_container))
    assert not page.save_finding_btn.isEnabled()
    page.deleteLater()


def test_source_cards_list_used_sources_and_open_files(qt_app, case):
    page = make_page(case)
    answer(page, case, citations=citations_for(case)[:2], retrieved=4)
    assert "Used 2 of 4 sources" in texts(page._answer_view)
    cards = page.citation_panel.cards
    assert len(cards) == 2
    asked = []
    page.artifact_requested.connect(asked.append)
    next(b for b in cards[1].findChildren(QPushButton) if b.text() == "Open file").click()
    assert asked == [case.files[1].id]
    page.deleteLater()


def test_ask_next_fills_the_box_without_sending(qt_app, case, monkeypatch):
    page = make_page(case)
    sent = []
    monkeypatch.setattr(page, "_on_send", lambda: sent.append(True))
    answer(page, case)
    assert page.ask_next_buttons
    page.ask_next_buttons[0].click()
    assert "10.0.4.17" in page.input_edit.text()
    assert sent == []
    page.deleteLater()


def test_controls_stay_reachable_and_sources_move_below_1100(qt_app, case):
    page = make_page(case)
    page.resize(1300, 900)
    page.show()
    qt_app.processEvents()
    assert page._chat_splitter.orientation() == Qt.Orientation.Horizontal
    page.resize(1050, 900)
    qt_app.processEvents()
    assert page._chat_splitter.orientation() == Qt.Orientation.Vertical
    for control in (page.model_combo, page.mode_combo, page.send_btn, page.input_edit,
                    page.graph_expansion_check, page.clear_context_btn, page.status_strip,
                    page.status_strip.refresh_btn, page.copy_btn, page.more_btn):
        assert control.isVisible()
    assert page.graph_expansion_check.text() == "Follow linked entities"
    page.close()


def test_copy_is_offered_only_when_there_is_an_answer(qt_app, case):
    page = make_page(case)
    assert not page.copy_btn.isEnabled()
    answer(page, case)
    assert page.copy_btn.isEnabled()
    page._reset_conversation()
    assert not page.copy_btn.isEnabled()
    page.deleteLater()


def test_source_numbers_sit_under_their_claim_not_across_the_row(qt_app):
    view = ClaimAnswerView("Short one [Source 1].", [cite(1)])
    view.resize(900, 300)
    view.show()
    qt_app.processEvents()
    label = next(w for w in view.findChildren(QLabel) if w.text() == "Short one.")
    badge = next(b for b in view.findChildren(QPushButton) if b.objectName() == "SourceBadge")
    assert badge.y() >= label.geometry().bottom()
    assert badge.x() == label.x()
    view.close()


def test_identifiers_in_a_passage_are_marked_and_markup_stays_literal(qt_app):
    card = SourceCard({**cite(1), "snippet": "<img src=x> sent to 10.0.4.17 at night"})
    label = card.findChild(QLabel, "Mono")
    assert label.textFormat() == Qt.TextFormat.RichText
    assert ">10.0.4.17</span>" in label.text()
    assert "&lt;img src=x&gt;" in label.text()
    assert "<img" not in label.text()
    card.deleteLater()


def test_a_late_identifier_is_still_in_the_passage_shown(qt_app):
    card = SourceCard({**cite(1), "snippet": "word " * 80 + "mail evil@x.com now"})
    assert "evil@x.com" in card.findChild(QLabel, "Mono").text()
    card.deleteLater()
