"""Screen problems an investigator would notice first."""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from PySide6.QtCore import Qt

from app.examination.models import ExaminationOperation
from app.examination.service import ExaminationService
from app.ui.base import CaseContext, file_tag
from tests.test_evidence_page import case_user, page, service, session  # noqa: F401


def show_hidden(qt_app, widget, width, height):
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    widget.resize(width, height)
    widget.show()
    qt_app.processEvents()


def test_evidence_columns_fit_their_contents_on_the_first_visit(qt_app, page):  # noqa: F811
    # As in the app: the table is on screen while empty, then rows arrive.
    page.table_model.removeRows(0, page.table_model.rowCount())
    show_hidden(qt_app, page, 1106, 650)
    page.refresh()
    qt_app.processEvents()
    table = page.table_view
    header = table.horizontalHeader()
    for column in range(page.table_model.columnCount() - 1):
        assert header.sectionSize(column) >= table.sizeHintForColumn(column), column


def test_examination_history_is_listed_before_evidence_is_selected(
    qt_app, session, service, case_user  # noqa: F811
):
    from app.ui.pages.examination_page import ExaminationPage

    case, user, evidence = case_user
    user.role = "admin"
    exams = ExaminationService(session)
    job = exams.create_job(
        case.id, evidence.id, ExaminationOperation.FILE_TRAVERSAL, created_by=user
    )
    session.commit()
    widget = ExaminationPage()
    widget.set_exam_service(exams)
    widget.set_evidence_service(service)
    widget.set_case_context(CaseContext(case.id, case.case_id, "Case", "open", "medium", "T"))

    assert widget.evidence_combo.currentData() is None
    assert [listed.job_id for listed in widget._jobs] == [job.job_id]

    # A verified item's job can be run from the history without picking it first.
    service.verify_integrity(evidence.id, user)
    session.commit()
    widget.refresh()
    widget.jobs_table.selectRow(0)
    assert widget.start_btn.isEnabled()
    widget.deleteLater()


def test_ai_chat_keeps_most_of_a_laptop_screen(qt_app, monkeypatch):
    from app.ui.pages.ai_analysis_page import AIAnalysisPage

    monkeypatch.setattr(AIAnalysisPage, "_refresh_models", lambda self: None)
    widget = AIAnalysisPage()
    widget.cloud_consent_check.show()
    show_hidden(qt_app, widget, 1106, 616)
    assert widget.status_strip._status_columns == 8
    assert widget.chat_scroll.height() >= 260
    widget.close()


def test_the_case_header_uses_the_case_reference(monkeypatch, session, case_user):  # noqa: F811
    import app.db.session as db_session
    from app.ui.main_window import NavigationController

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(db_session, "session_scope", scope)
    case = case_user[0]
    opened = []
    nav = SimpleNamespace(
        case_shell=SimpleNamespace(set_case_context=opened.append),
        _stack=SimpleNamespace(setCurrentWidget=lambda widget: None),
        main_window=SimpleNamespace(
            statusBar=lambda: SimpleNamespace(showMessage=lambda message: None)
        ),
    )

    NavigationController.open_case(nav, case.id, "Case", "open", "medium", "T", notify=False)

    assert opened[0].case_id_str == "C-1"


def test_overview_shows_one_correctly_labelled_artifacts_button(qt_app):
    from app.ui.pages.overview_page import OverviewPage

    widget = OverviewPage()
    # "&&" is how Qt draws a literal ampersand; a single one becomes a shortcut.
    assert widget.manual_entry_button.text() == "Open Artifacts && Search"

    widget.update_recommendation({"key": "artifacts"})
    assert widget.recommendation_button.text() == "Open Artifacts && Search"
    assert widget.manual_entry_button.isHidden()

    widget.update_recommendation({"key": "reports"})
    assert not widget.manual_entry_button.isHidden()
    widget.deleteLater()


def test_a_case_reference_with_slashes_still_makes_a_file_name():
    assert file_tag('FIR 12/2026: "A?"', 7) == "FIR 12-2026- -A--"
    assert file_tag(" . ", 7) == "case-7"
