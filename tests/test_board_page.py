"""The Board: what to do next, what connects, and what has happened."""
from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QMainWindow, QPushButton
from sqlalchemy.orm import sessionmaker

from app.artifacts.filters import TimeFilter
from app.artifacts.models import EntityType
from app.audit.service import AuditService
from app.cases.service import CaseService
from app.ui.base import CaseContext, StateStackedWidget
from app.ui.main_window import NavigationController
from app.ui.pages.board_page import BoardPage

WHEN = datetime(2026, 3, 14, 2, 10, tzinfo=UTC)
CENTRE = "ops@example.test"


def wait_for(qt_app, ready, seconds=10.0):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "timed out"
        qt_app.processEvents()
        time.sleep(0.01)


@pytest.fixture
def case(case_factory, monkeypatch):
    from app.db import session as db

    factory = case_factory()
    engine = factory.session.get_bind()
    monkeypatch.setattr(db, "_engine", engine)
    monkeypatch.setattr(db, "_session_factory",
                        sessionmaker(bind=engine, expire_on_commit=False, autoflush=False))
    return factory


def linked_case(factory, files=3, extra_value="update.example.test"):
    """One identifier in several files, one linked identifier of each status."""
    disk = factory.evidence("disk.dd")
    text = f"one\nmail {CENTRE} now"
    start = text.index(CENTRE)
    centres = []
    for number in range(files):
        artifact = factory.artifact(disk, f"note{number}.txt", text, created=WHEN)
        artifact.content_hash = "ab" * 32
        centres.append(factory.entity(
            artifact, EntityType.EMAIL, CENTRE, start, start + len(CENTRE)))
    host = factory.entity(centres[0].artifact, EntityType.URL, extra_value)
    other = factory.entity(centres[0].artifact, EntityType.IP_ADDRESS, "10.0.4.17")
    factory.relationship(centres[0], host, status="confirmed", score=0.9)
    factory.relationship(centres[0], other, status="pending", score=0.5)
    # Enough unrelated files that the centre is not common to the whole case.
    for number in range(files + 6):
        filler = factory.artifact(disk, f"filler{number}", "x")
        factory.entity(filler, EntityType.EMAIL, f"filler{number}@x.test")
    factory.session.commit()
    return disk


def board(qt_app, factory, width=1300):
    page = BoardPage()
    page.resize(width, 700)
    page.show()
    page.set_case_service(CaseService(factory.session))
    case = factory.case
    page.set_case_context(
        CaseContext(case.id, case.case_id, case.title, "open", "medium", "T"))
    settle(qt_app, page)
    return page


def settle(qt_app, page):
    wait_for(qt_app, lambda: not page.loader.busy())
    qt_app.processEvents()


def texts(widget):
    found = [w.text() for w in widget.findChildren(QLabel) if w.isVisibleTo(widget)]
    found += [w.text() for w in widget.findChildren(QPushButton) if w.isVisibleTo(widget)]
    return "\n".join(found)


def node(page, name):
    return next(n for n in page.map.nodes() if name in n.accessibleName())


# ------------------------------------------------------------- next step card

def test_the_card_names_the_next_step_and_opens_its_page(qt_app, case):
    page = board(qt_app, case)
    step = CaseService(case.session).get_case_overview(case.case.id)["next_action"]
    assert page.step_title.text() == step["title"]
    assert page.step_detail.text() == step["detail"]
    routes = []
    page.next_action_requested.connect(routes.append)
    page.step_button.click()
    assert routes == [step["key"]]
    assert "only verified" not in texts(page).lower()
    page.close()


@pytest.mark.parametrize(("part", "states"), [
    ("evidence", ["now", "later", "later", "later", "later"]),
    ("index", ["done", "done", "now", "later", "later"]),
    ("report", ["done", "done", "done", "done", "now"]),
    ("done", ["done"] * 5),
])
def test_the_five_part_bar_says_where_the_case_is(qt_app, part, states):
    page = BoardPage()
    page.set_step({"part": part, "key": "reports", "title": "t", "detail": "d"})
    assert [strip.property("state") for strip, _ in page.parts] == states
    words = {"done": "Done", "now": "Now", "later": "Later"}
    for (_, label), state, name in zip(
        page.parts, states, ("Evidence", "Examine", "Index", "Findings", "Report"),
        strict=True,
    ):
        assert name in label.text()
        assert words[state] in label.text()
    page.deleteLater()


def test_other_work_is_listed_and_opens_its_page(qt_app):
    page = BoardPage()
    page.set_more([
        {"key": "findings", "title": "Review case findings", "detail": "2 finding(s) need review."},
    ])
    routes = []
    page.next_action_requested.connect(routes.append)
    assert page.more_box.isHidden() is False
    assert [b.text() for b in page.more_buttons] == ["Review case findings"]
    page.more_buttons[0].click()
    assert routes == ["findings"]
    page.set_more([])
    assert page.more_box.isHidden()
    page.deleteLater()


def test_stage_problems_are_listed_under_the_card(qt_app):
    page = BoardPage()
    page.set_stages({
        "evidence": {"status": "needs_attention", "detail": "1 item failed its hash"},
        "examination": {"status": "in_progress", "detail": "1 examination running"},
        "artifacts": {"status": "complete", "detail": "all indexed"},
        "analysis": {"status": "not_started", "detail": "waiting"},
    })
    shown = page.stage_list.text()
    assert "Evidence needs attention: 1 item failed its hash" in shown
    assert "Examination in progress: 1 examination running" in shown
    assert "all indexed" not in shown
    assert "waiting" not in shown
    page.set_stages({})
    assert page.stage_list.isHidden()
    page.deleteLater()


# ------------------------------------------------------------- the map

def test_points_are_tabbable_stay_put_and_select_without_recentring(qt_app, case):
    linked_case(case)
    page = board(qt_app, case)
    nodes = page.map.nodes()
    assert len(nodes) == 1 + 3 + 2
    assert all(n.focusPolicy() & Qt.FocusPolicy.TabFocus for n in nodes)
    page.map.grab()
    before = [n.geometry() for n in nodes]
    page.map.grab()
    assert [n.geometry() for n in page.map.nodes()] == before
    centre = page.map.nodes()[0]
    assert CENTRE in centre.accessibleName()
    assert page.inspector_value.text() == CENTRE
    node(page, "note1.txt").click()
    assert page.inspector_value.text() == "note1.txt"
    assert page.map.nodes()[0] is centre
    assert [n.geometry() for n in page.map.nodes()] == before
    page.close()


def test_suggested_links_are_dashed_and_confirmed_links_solid(qt_app, case):
    linked_case(case)
    page = board(qt_app, case)
    styles = {n.accessibleName(): style for n, style, _ in page.map.edges()}
    host = next(v for k, v in styles.items() if "update.example.test" in k)
    ip = next(v for k, v in styles.items() if "10.0.4.17" in k)
    assert host == Qt.PenStyle.SolidLine
    assert ip == Qt.PenStyle.DashLine
    assert "confirmed link" in node(page, "update.example.test").accessibleName()
    assert "suggested link" in node(page, "10.0.4.17").accessibleName()
    page.close()


def test_a_mention_line_is_shown_only_when_one_is_known(qt_app, case):
    disk = linked_case(case)
    plain = case.artifact(disk, "binary.bin", "", created=WHEN)
    case.entity(plain, EntityType.EMAIL, CENTRE)
    page = board(qt_app, case)
    node(page, "note0.txt").click()
    assert "First mention, line 2" in texts(page)
    node(page, "binary.bin").click()
    assert "First mention" not in texts(page)
    page.close()


def test_the_identifier_inspector_and_its_three_actions(qt_app, case):
    linked_case(case)
    page = board(qt_app, case)
    shown = texts(page)
    for expected in ("Selected: email address", "Appears in", "3 files",
                     "First seen", "Last seen", "Show the 3 files"):
        assert expected in shown, expected
    got = []
    page.show_identifier_requested.connect(lambda i: got.append(("show", i.normalized_value)))
    page.ask_requested.connect(lambda q: got.append(("ask", q)))
    page.add_to_finding_requested.connect(lambda i: got.append(("add", i.normalized_value)))
    page.show_button.click()
    page.ask_button.click()
    page.add_button.click()
    assert got == [
        ("show", CENTRE),
        ("ask", f"What do the files say about {CENTRE}?"),
        ("add", CENTRE),
    ]
    page.close()


def test_the_file_inspector_and_open_in_files(qt_app, case):
    linked_case(case)
    page = board(qt_app, case)
    opened = []
    page.show_file_requested.connect(opened.append)
    point = node(page, "note2.txt")
    point.click()
    assert "ab" * 32 in texts(page)
    assert "14 Mar 2026" in texts(page)
    assert page.add_button.isHidden()
    assert page.ask_button.isHidden()
    page.open_button.click()
    assert opened == [point.item.db_id]
    page.close()


def test_more_files_open_files_with_the_identifier(qt_app, case):
    linked_case(case, files=11)
    page = board(qt_app, case)
    got = []
    page.show_identifier_requested.connect(lambda i: got.append(i.normalized_value))
    node(page, "3 more files").click()
    assert got == [CENTRE]
    full = []
    page.open_full_map_requested.connect(lambda: full.append(True))
    page.full_map_button.click()
    assert full == [True]
    page.close()


def test_evidence_values_are_elided_and_literal(qt_app, case):
    long_value = "a" * 300 + "@x.test"
    linked_case(case, extra_value="<b>x</b>")
    for number in range(2):
        artifact = case.artifact(case.evidence("more.dd"), f"<i>{number}</i>", "x")
        case.entity(artifact, EntityType.EMAIL, long_value)
    case.session.commit()
    page = board(qt_app, case)
    width = page.width()
    point = node(page, "<b>x</b>")
    assert point.text() == "<b>x</b>"
    assert point.toolTip().startswith("&lt;b&gt;")
    point.click()
    assert page.inspector_value.text() == "<b>x</b>"
    assert page.inspector_value.textFormat() == Qt.TextFormat.PlainText
    page.inspect_text(long_value)
    qt_app.processEvents()
    assert page.width() == width
    assert page.scroll_area.horizontalScrollBar().maximum() == 0
    page.close()


# ------------------------------------------------------------- the record

def test_the_case_record_lists_recent_entries_and_opens_history(qt_app, case):
    from app.evidence.models import CustodyEvent

    disk = case.evidence("disk.dd")
    case._add(CustodyEvent(
        evidence_id=disk.id, event_type="registered", performed_by_id=case.user.id,
        description="<b>disk.dd</b> registered"))
    AuditService(case.session).log_event(
        event_type="search", action="search artifacts", result="success",
        user=case.user, case_id=case.case.id)
    case.session.commit()
    page = board(qt_app, case)
    rows = [page.record.item(i).text() for i in range(page.record.count())]
    assert any("<b>disk.dd</b> registered" in row for row in rows)
    assert any("search artifacts" in row for row in rows)
    opened = []
    page.history_requested.connect(lambda: opened.append(True))
    page.record.itemActivated.emit(page.record.item(0))
    assert opened
    page.set_history({"removed_artifacts": 7, "reports": 2})
    assert "7 retained artifact(s)" in page.history_note.text()
    assert "2 completed report(s)" in page.history_note.text()
    page.close()


# ------------------------------------------------------------- empty and failing

def test_empty_states_say_what_to_do(qt_app, case):
    page = board(qt_app, case)
    routes = []
    page.next_action_requested.connect(routes.append)
    assert "Add evidence" in page.map.message()
    page.empty_button.click()

    disk = case.evidence("disk.dd")
    page.on_page_shown()
    settle(qt_app, page)
    assert "Run an examination" in page.map.message()
    page.empty_button.click()

    from app.examination.models import ExaminationJob, ExaminationOperation, JobStatus

    case._add(ExaminationJob(
        job_id="JOB-1", case_id=case.case.id, evidence_id=disk.id,
        operation=list(ExaminationOperation)[0], status=JobStatus.COMPLETED,
        created_by_id=case.user.id))
    page.on_page_shown()
    settle(qt_app, page)
    assert "wait for analysis or start it" in page.map.message()
    page.empty_button.click()
    assert routes == ["evidence", "examination", "entities"]
    page.close()


def test_a_time_range_changes_the_map_and_inspector_only(qt_app, case):
    linked_case(case)
    page = board(qt_app, case)
    title, rows = page.step_title.text(), page.record.count()
    page.set_time_filter(TimeFilter("created", end=datetime(2020, 1, 1, tzinfo=UTC)))
    settle(qt_app, page)
    assert not page.map.nodes()
    assert "time range" in page.map.message()
    assert page.inspector.isHidden()
    assert (page.step_title.text(), page.record.count()) == (title, rows)
    page.set_time_filter(None)
    settle(qt_app, page)
    assert page.map.nodes()
    assert not page.inspector.isHidden()
    page.close()


def test_the_selected_identifier_is_pinned_at_first_seen(qt_app, case):
    linked_case(case)
    page = BoardPage()
    pins = []
    page.pin_changed.connect(lambda when, label: pins.append((when, label)))
    page.set_case_service(CaseService(case.session))
    page.set_case_context(CaseContext(case.case.id, "C", "t", "open", "medium", "T"))
    assert page.map_stack.currentIndex() != StateStackedWidget.STATE_CONTENT  # loading
    settle(qt_app, page)
    when, label = pins[-1]
    assert when.replace(tzinfo=None) == WHEN.replace(tzinfo=None)
    assert label == f"{CENTRE} first seen"
    page.deleteLater()


def test_a_failed_map_query_offers_retry_and_keeps_the_rest(qt_app, case, monkeypatch):
    from app.analysis.service import AnalysisService

    linked_case(case)
    real = AnalysisService.link_map

    def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(AnalysisService, "link_map", broken)
    page = board(qt_app, case)
    retry = page.map_stack.currentWidget().findChild(QPushButton, "StateRetry")
    assert retry is not None
    assert not retry.isHidden()
    assert "database is locked" in texts(page.map_stack.currentWidget())
    assert page.step_title.text()
    assert page.record.isVisibleTo(page)
    monkeypatch.setattr(AnalysisService, "link_map", real)
    retry.click()
    settle(qt_app, page)
    assert page.map.nodes()
    page.close()


@pytest.mark.parametrize(("width", "beside"), [(1300, True), (1000, False), (500, False)])
def test_a_narrow_page_puts_the_right_column_below_the_map(qt_app, case, width, beside):
    linked_case(case)
    page = board(qt_app, case, width)
    map_box = page.map_panel.geometry()
    side_box = page.side.geometry()
    if beside:
        assert side_box.left() > map_box.right()
    else:
        assert side_box.top() > map_box.bottom()
    assert page.scroll_area.horizontalScrollBar().maximum() == 0
    page.close()


# ------------------------------------------------------------- in the shell

def test_the_board_is_wired_to_the_case_pages(qt_app, case):
    linked_case(case)
    window = QMainWindow()
    nav = NavigationController(window)
    nav._current_user = case.user
    shell = nav.case_shell
    shell.set_case_context(
        CaseContext(case.case.id, case.case.case_id, case.case.title, "open", "medium", "T"))
    shell.show_page_by_key("overview")
    page = shell.overview_page
    assert isinstance(page, BoardPage)
    wait_for(qt_app, lambda: not shell.loader.busy())
    assert shell.spine.pin() is not None

    page.ask_button.click()
    assert shell.pages_stack.currentWidget() is shell.ai_page
    assert shell.ai_page.input_edit.text() == f"What do the files say about {CENTRE}?"
    assert shell.ai_page._messages == [shell.ai_page._hint_widget]  # filled in, not sent
    assert shell.spine.pin() is None

    shell.show_page_by_key("overview")
    wait_for(qt_app, lambda: not shell.loader.busy())
    page.full_map_button.click()
    assert shell.pages_stack.currentWidget() is shell.entities_page
    assert shell.rail.button("overview").isChecked()

    shell.show_page_by_key("overview")
    wait_for(qt_app, lambda: not shell.loader.busy())
    added = []
    shell._add_to_finding = added.append
    page.add_button.click()
    assert len(added[0]) == 3

    page.show_button.click()
    wait_for(qt_app, lambda: not shell.loader.busy())
    assert shell.pages_stack.currentWidget() is shell.artifacts_page
    assert shell.artifacts_page.table_model.rowCount() == 3

    nav.shutdown()
    window.deleteLater()


def test_the_whole_map_is_on_screen_beside_a_taller_column(qt_app, case):
    linked_case(case)
    page = board(qt_app, case, 1300)
    page.resize(1300, 560)
    qt_app.processEvents()
    assert page.map_panel.geometry().bottom() < page.scroll_area.viewport().height()
    page.resize(900, 560)
    qt_app.processEvents()
    assert page.map_panel.height() >= page.map_panel.minimumSizeHint().height()
    page.close()


def test_the_board_follows_the_date_field_the_spine_picks(qt_app, case):
    disk = case.evidence("disk.dd")
    for number in range(2):
        artifact = case.artifact(disk, f"n{number}", "x", modified=WHEN)
        case.entity(artifact, EntityType.EMAIL, CENTRE)
    case.session.commit()
    window = QMainWindow()
    nav = NavigationController(window)
    nav._current_user = case.user
    shell = nav.case_shell
    shell.set_case_context(
        CaseContext(case.case.id, case.case.case_id, case.case.title, "open", "medium", "T"))
    shell.show_page_by_key("overview")
    wait_for(qt_app, lambda: not shell.loader.busy())
    assert shell.spine.field() == "modified"
    assert "14 Mar 2026" in texts(shell.overview_page.inspector)
    nav.shutdown()
    window.deleteLater()


def test_switching_pages_never_reads_the_overview_on_the_window_thread(
    qt_app, case, monkeypatch
):
    """The overview scans every file's text, which froze each rail click."""
    import threading

    linked_case(case)
    real = CaseService.get_case_overview
    threads = []

    def recording(self, case_id):
        threads.append(threading.current_thread())
        return real(self, case_id)

    monkeypatch.setattr(CaseService, "get_case_overview", recording)
    window = QMainWindow()
    nav = NavigationController(window)
    nav._current_user = case.user
    shell = nav.case_shell
    shell.set_case_context(
        CaseContext(case.case.id, case.case.case_id, case.case.title, "open", "medium", "T"))
    shell.show_page_by_key("evidence")
    shell.show_page_by_key("overview")
    wait_for(qt_app, lambda: not shell.loader.busy())

    assert threads
    assert threading.main_thread() not in threads
    assert shell.overview_page.step_title.text()
    nav.shutdown()
    window.deleteLater()


def test_a_failed_overview_does_not_claim_the_case_has_no_evidence(qt_app, case):
    linked_case(case)
    page = board(qt_app, case)
    page._on_overview_error("disk busy")
    page._on_map(None)
    assert "Add evidence" not in page.map._message.text()
    assert not page.empty_button.isVisible()


def test_the_map_fills_the_height_of_the_column_beside_it(qt_app, case):
    linked_case(case)
    page = board(qt_app, case, 1300)
    page.resize(1300, 900)
    qt_app.processEvents()
    page.resize(1300, 901)
    qt_app.processEvents()
    assert page.map_panel.height() >= page.side.sizeHint().height() - 4
    page.close()
