"""The Files page: headline, mode and filter chips, result rows and preview."""
from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QStyleOptionViewItem
from sqlalchemy import text

from app.artifacts.filters import IdentifierFilter, TimeFilter
from app.artifacts.models import EntityType
from app.artifacts.service import SearchService
from app.db.session import _FTS_TABLE_SQL, _FTS_TRIGGER_SQL
from app.ui.base import CaseContext
from app.ui.pages import artifacts_search_page as module
from app.ui.pages.artifacts_search_page import (
    ArtifactDetailPane,
    ArtifactDocumentDialog,
    ArtifactsSearchPage,
    match_ranges,
)
from app.util.time import format_local

EMAIL = IdentifierFilter(EntityType.EMAIL, "x@y.com", "x@y.com")
WHEN = datetime(2026, 3, 14, 2, 10, tzinfo=UTC)


def wait_for(app, done, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if done():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


@pytest.fixture
def factory(case_factory):
    factory = case_factory()
    with factory.session.get_bind().begin() as connection:
        connection.execute(text(_FTS_TABLE_SQL))
        for statement in _FTS_TRIGGER_SQL:
            connection.execute(text(statement))
    disk = factory.evidence("disk.dd")
    factory.first = factory.artifact(disk, "a.txt", "send to x@y.com", created=WHEN)
    factory.second = factory.artifact(disk, "b.txt", "reply from x@y.com")
    factory.third = factory.artifact(disk, "c.txt", "wallet notes")
    for artifact in (factory.first, factory.second):
        factory.entity(artifact, EntityType.EMAIL, "x@y.com")
    factory.entity(factory.first, EntityType.URL, "update.local")
    factory.entity(factory.first, EntityType.FILE_PATH, "/tmp/a")
    return factory


@pytest.fixture
def page(qt_app, factory):
    page = ArtifactsSearchPage()
    page.set_search_service(SearchService(factory.session))
    page.set_case_context(
        CaseContext(factory.case.id, "CASE-1", "Case", "open", "normal", "T")
    )
    yield page
    page.shutdown()
    page.close()


def names(page):
    model = page.table_model
    return [model.get_artifact_at_row(r).name for r in range(model.rowCount())]


def finish_search(qt_app, page):
    wait_for(qt_app, lambda: not page._search_active)


def test_mode_buttons_use_plain_words_for_the_same_three_modes(page):
    tabs = page.mode_tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == [
        "Exact words", "By meaning", "Both",
    ]
    tabs.setCurrentIndex(1)
    assert not page.regex_check.isEnabled()
    tabs.setCurrentIndex(2)
    assert page.regex_check.isEnabled()


def test_headline_counts_the_case_then_the_search(qt_app, page):
    assert page.headline_label.text() == "3 files in this case"
    page.run_query("x@y.com")
    finish_search(qt_app, page)
    assert page.headline_label.text() == "2 files mention x@y.com"
    page.type_filter.setCurrentText("document")
    page.run_query("x@y.com")
    finish_search(qt_app, page)
    # A type filter narrowed the search, so it does not claim "0 files mention".
    assert page.headline_label.text() == "0 results for x@y.com"


def test_filter_chips_are_present(page):
    for chip in (
        page.type_filter, page.evidence_filter, page.content_filter,
        page.regex_check, page.date_preset, page.identifier_chip,
    ):
        assert chip.property("chip") is True
    assert page.identifier_chip.isHidden()
    assert page.content_filter.itemText(0) == "Any content"


def test_row_shows_name_snippet_and_local_time(page):
    table = page.table_view
    shown = [c for c in range(page.table_model.columnCount()) if not table.isColumnHidden(c)]
    assert [page.table_model.HEADERS[c] for c in shown] == ["Name", "Evidence", "Excerpt", "Created"]
    model = page.table_model
    assert model.item(0, 2).text() == "a.txt"
    assert model.item(0, 8).text() == format_local(WHEN, "%d %b %Y %H:%M")
    assert model.item(1, 8).text() == ""
    assert table.itemDelegateForColumn(6) is page.snippet_delegate
    # Two evidence items can hold a file of the same name: the row says which.
    shown_text = model.index(0, 3).data(Qt.ItemDataRole.DisplayRole)
    assert " — " in shown_text  # the model keeps the full label for tooltips and copying
    option = QStyleOptionViewItem()
    table.itemDelegateForColumn(3).initStyleOption(option, model.index(0, 3))
    assert " — " not in option.text


def test_matches_are_found_without_regard_to_case():
    assert match_ranges("Wallet and wallet", ["wallet"]) == [(0, 6), (11, 17)]
    assert match_ranges("a+b", ["a+b"]) == [(0, 3)]
    assert match_ranges("nothing", []) == []


def test_preview_actions_and_provenance(qt_app, page, factory):
    page.show_artifact(factory.first.id)
    pane = page.detail_pane
    assert pane.add_button.text() == "Add to finding"
    assert pane.expand_button.text() == "Open viewer"
    assert not pane.delete_button.isHidden()
    labels = [action.text() for action in pane.copy_menu_button.menu().actions()]
    assert labels == ["Hash", "Artifact ID", "Path"]
    assert pane.content_text.toPlainText() == "send to x@y.com"
    details = pane.metadata_label.text()
    for part in ("Evidence: ", "Path: ", "Size: ", "Index: "):
        assert part in details
    assert pane.hash_label.text() == "SHA-256:"

    asked = []
    pane.add_to_finding_requested.connect(asked.append)
    pane.add_button.click()
    assert asked == [[factory.first.id]]


def test_also_here_filters_to_the_identifier_and_the_chip_removes_it(page, factory):
    page.show_artifact(factory.first.id)
    chips = page.detail_pane.also_here_buttons()
    assert [chip.text() for chip in chips] == ["x@y.com in 2 files", "update.local"]
    chips[0].click()
    assert names(page) == ["a.txt", "b.txt"]
    assert page.headline_label.text() == "2 files mention x@y.com"
    assert not page.identifier_chip.isHidden()
    assert "x@y.com" in page.identifier_chip.text()

    page.identifier_chip.click()
    assert page.identifier_chip.isHidden()
    assert names(page) == ["a.txt", "b.txt", "c.txt"]


def test_a_query_stays_inside_the_identifier_filter(qt_app, page):
    page.show_identifier(EMAIL)
    page.query_edit.setText("reply")
    page._on_search()
    finish_search(qt_app, page)
    assert names(page) == ["b.txt"]
    assert page.headline_label.text() == "1 result for reply"
    assert page._active_audit[2]["identifier"] == "email:x@y.com"


def test_switching_case_drops_the_identifier_filter(page, factory):
    page.show_identifier(EMAIL)
    page.set_case_context(
        CaseContext(factory.case.id, "CASE-1", "Case", "open", "normal", "T")
    )
    assert page.identifier_chip.isHidden()
    assert len(names(page)) == 3


def test_show_all_and_indexing_stay_reachable(page):
    page.show_identifier(EMAIL)
    page.show_all_btn.click()
    assert len(names(page)) == 3
    assert page.identifier_chip.isHidden()
    page.index_options_toggle.setChecked(True)
    for button in (page.index_btn, page.rebuild_index_btn):
        assert not button.isHidden()


def test_a_capped_regex_search_says_so(page):
    page.regex_check.setChecked(True)
    page.search_service.last_capped = True
    page._active_regex, page._active_mode = True, "Keyword"
    page._last_search_query = "w+"
    page._on_search_finished([])
    assert "stopped at its limit" in page.result_summary.text()


def test_viewer_keeps_maximise_and_match_buttons(qt_app, factory):
    dialog = ArtifactDocumentDialog(factory.first, "send")
    for name in ("maximize_button", "previous_match_button", "next_match_button"):
        assert hasattr(dialog, name)
    dialog.close()


@pytest.mark.parametrize(("width", "orientation"), [
    (920, Qt.Orientation.Vertical), (1200, Qt.Orientation.Horizontal),
])
def test_preview_moves_below_on_narrow_windows(qt_app, page, width, orientation):
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.resize(width, 700)
    page.show()
    qt_app.processEvents()
    assert page.results_splitter.orientation() == orientation
    assert page.width() == width
    assert page.minimumSizeHint().width() <= width
    assert not page.table_view.horizontalScrollBar().isVisible()
    assert not page.detail_scroll.horizontalScrollBar().isVisible()


def test_stacked_layout_leaves_room_for_the_list(qt_app, page):
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.resize(920, 640)
    page.show()
    qt_app.processEvents()
    results, preview = page.results_splitter.sizes()
    assert results >= preview


def test_a_name_only_match_is_not_called_a_semantic_result(qt_app, factory):
    pane = ArtifactDetailPane()
    pane.set_artifact(factory.third, "c.txt", "c.txt", ["name"])
    assert pane.match_status.text() == "Matched in name."
    # A meaning match is in the content but has no literal words to highlight.
    pane.set_artifact(factory.third, "currency", "wallet notes", ["content"])
    assert "semantic result" in pane.match_status.text()


def test_hostile_names_are_shown_literally(qt_app, factory):
    disk = factory.evidence("other.dd")
    hostile = factory.artifact(disk, "<img src=x>", "body")
    hostile.source_path = "/" + "p" * 300
    plain = factory.artifact(disk, "a.txt", "body")
    pane = ArtifactDetailPane()
    pane.resize(380, 600)
    pane.set_artifact(plain)
    qt_app.processEvents()
    usual_width = pane.minimumSizeHint().width()
    pane.set_artifact(hostile)
    qt_app.processEvents()
    assert pane.title.text() == "<img src=x>"
    assert pane.title.textFormat() == Qt.TextFormat.PlainText
    assert pane.metadata_label.textFormat() == Qt.TextFormat.PlainText
    # A long name or path must not widen the pane.
    assert pane.minimumSizeHint().width() == usual_width
    model = module.ArtifactTableModel()
    model.populate([{"artifact": hostile, "snippet": ""}])
    assert "<img" not in model.item(0, 2).toolTip()


@pytest.mark.parametrize(
    "query", ["a.b@c.com", "C:\\x\\y", '"unclosed', "report (final", "a AND", "NEAR(", "*"])
def test_awkward_queries_end_in_results_or_a_plain_message(qt_app, page, monkeypatch, query):
    messages = []
    monkeypatch.setattr(
        module.QMessageBox, "critical", lambda *args: messages.append(args[-1])
    )
    page.run_query(query)
    finish_search(qt_app, page)
    assert page.query_edit.text() == query
    assert messages == []  # no dialog: the page says it in place
    shown = page.headline_label.text() + page.empty_results.text()
    for driver_text in ("Traceback", "fts5", "syntax error", "unterminated", "Details"):
        assert driver_text not in shown
    # Results for this query or a plain refusal, never the previous list left up.
    assert page.empty_results.text()
    assert not page.table_view.isVisibleTo(page)


def test_run_query_waits_for_a_search_already_running(qt_app, page):
    page.run_query("wallet")
    page.run_query("x@y.com")
    wait_for(qt_app, lambda: not page._search_active and names(page) == ["a.txt", "b.txt"])


def test_a_1601_range_from_the_spine_lists_its_file(qt_app, page, factory):
    """A zero FILETIME is 1601, and the spine can select it, so Files must too."""
    disk = factory.evidence("old.dd")
    factory.artifact(disk, "zero.txt", "x", created=datetime(1601, 1, 1, tzinfo=UTC))
    factory.session.commit()
    chosen = TimeFilter(
        "created", datetime(1601, 1, 1, tzinfo=UTC), datetime(1636, 6, 7, tzinfo=UTC))

    page.set_time_filter(chosen)
    wait_for(qt_app, lambda: names(page) == ["zero.txt"])
    assert page.time_filter() == chosen


def test_showing_an_identifier_keeps_the_range_it_was_counted_in(qt_app, page):
    chosen = TimeFilter("created", WHEN, WHEN)
    page.set_time_filter(chosen)
    announced = []
    page.time_filter_changed.connect(announced.append)

    page.show_identifier(EMAIL)

    wait_for(qt_app, lambda: names(page) == ["a.txt"])  # b.txt has no date
    assert page.time_filter() == chosen
    assert announced == []


def test_another_case_starts_with_an_empty_search_box(qt_app, page, factory):
    page.run_query("wallet")
    finish_search(qt_app, page)
    same = CaseContext(factory.case.id, "CASE-1", "Case", "open", "normal", "T")
    page.set_case_context(same)
    assert page.query_edit.text() == "wallet"

    page.set_case_context(CaseContext(factory.case.id + 1, "CASE-2", "B", "open", "normal", "T"))
    assert page.query_edit.text() == ""
