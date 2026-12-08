"""The time spine: one range per case, shared by the case pages."""
from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta, timezone

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMainWindow
from sqlalchemy.orm import sessionmaker

import app.util.time as app_time
from app.artifacts.filters import TimeFilter
from app.artifacts.service import SearchService
from app.artifacts.timeline_bins import build_bins
from app.findings.service import FindingService
from app.ui.base import CaseContext
from app.ui.case_loader import CaseLoader
from app.ui.main_window import NavigationController
from app.ui.time_spine import TimeSpine

IST = timezone(timedelta(hours=5, minutes=30))
BASE = datetime(2026, 3, 14, 2, 0, tzinfo=IST)


@pytest.fixture(autouse=True)
def ist(monkeypatch):
    monkeypatch.setattr(app_time, "_DEFAULT_TZ_NAME", "Asia/Kolkata")


def wait_for(qt_app, ready, seconds=10.0):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "timed out"
        qt_app.processEvents()
        time.sleep(0.01)


# ------------------------------------------------------------------ bins

@pytest.mark.parametrize("span", [
    timedelta(minutes=10), timedelta(days=3), timedelta(days=4 * 365),
])
def test_bins_never_exceed_the_room_and_count_every_file(span):
    times = [BASE + span * i / 99 for i in range(100)]
    bins = build_bins(times, 60)
    assert 0 < len(bins) <= 60
    assert sum(count for _, _, count in bins) == 100
    assert bins[0][0] <= min(times)
    assert bins[-1][1] > max(times)
    assert all(left[1] == right[0] for left, right in zip(bins, bins[1:], strict=False))


def test_bins_survive_absurd_dates():
    times = [datetime(year, 6, 1, tzinfo=IST) for year in (1601, 1970, 2099)]
    times += [BASE + timedelta(minutes=i) for i in range(100)]
    for room in (1, 8, 120):
        bins = build_bins(times, room)
        assert len(bins) <= room
        assert sum(count for _, _, count in bins) == len(times)
    assert build_bins([datetime(9999, 12, 31, 23, 59, tzinfo=IST)], 10)
    assert build_bins([], 10) == []


# ------------------------------------------------------------------ the widget

def rows(created=(), modified=(), undated=0):
    out = [(i, BASE + timedelta(hours=h), None) for i, h in enumerate(created, 1)]
    out += [(len(out) + i, None, BASE + timedelta(hours=h)) for i, h in enumerate(modified, 1)]
    out += [(len(out) + i, None, None) for i in range(1, undated + 1)]
    # As the database returns them: UTC without an offset.
    return [
        (key, *(v.astimezone(UTC).replace(tzinfo=None) if v else None for v in values))
        for key, *values in out
    ]


@pytest.fixture
def spine(qt_app):
    widget = TimeSpine()
    widget.resize(900, 100)
    widget.show()
    widget.emitted = []
    widget.range_changed.connect(widget.emitted.append)
    yield widget
    widget.close()


def test_default_field_is_created_when_any_file_has_it(spine):
    spine.set_rows(rows(created=[0], modified=[1, 2]))
    assert spine.field() == "created"
    assert "Created" in spine.readout.text()
    other = TimeSpine()
    other.set_rows(rows(modified=[1, 2]))
    assert other.field() == "modified"
    assert "Modified" in other.readout.text()


def test_switching_the_field_changes_bars_readout_and_range(spine):
    spine.set_rows(rows(created=[0, 1, 2], modified=[5]))
    chosen = TimeFilter("created", BASE, BASE + timedelta(hours=1))
    spine.set_filter(chosen)
    assert spine.emitted == []
    spine.field_box.setCurrentIndex(spine.field_box.findData("modified"))
    assert sum(count for _, _, count in spine.bins()) == 1
    assert "Modified" in spine.readout.text()
    assert spine.emitted == [TimeFilter("modified", chosen.start, chosen.end)]


def test_undated_chip_counts_and_asks_for_those_files(spine):
    spine.set_rows(rows(created=[0, 1], undated=2))
    assert spine.undated_chip.text() == "2 files have no date"
    spine.set_filter(TimeFilter("created", BASE, BASE + timedelta(minutes=5)))
    assert spine.undated_chip.text() == "2 files have no date, hidden"
    asked = []
    spine.undated_requested.connect(lambda: asked.append(True))
    spine.undated_chip.click()
    assert asked == [True]
    spine.set_filter(None)
    spine.set_rows(rows(created=[0]))
    assert spine.undated_chip.isHidden()


def test_keys_and_all_files_move_extend_and_clear(qt_app, spine):
    spine.set_rows(rows(created=range(10)))
    qt_app.processEvents()  # the chart gets its width, as it does before any key press
    assert spine.all_button.text() == "All 10 files"
    spine.chart.setFocus()
    QTest.keyClick(spine.chart, Qt.Key.Key_Right)
    assert spine.emitted == []
    QTest.keyClick(spine.chart, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    bins = spine.bins()
    assert spine.emitted[-1] == TimeFilter(
        "created", bins[1][0], bins[2][1] - timedelta(seconds=1))
    QTest.keyClick(spine.chart, Qt.Key.Key_Escape)
    assert spine.emitted[-1] is None
    QTest.keyClick(spine.chart, Qt.Key.Key_Return)
    assert spine.emitted[-1] is not None
    spine.all_button.click()
    assert spine.emitted[-1] is None


def test_a_long_readout_never_widens_the_window(qt_app, spine):
    spine.set_rows(rows(created=range(10)))
    qt_app.processEvents()
    spine.choose_bins(0, 1)
    assert spine.readout.toolTip() == spine.readout.text()
    needed = spine.minimumSizeHint().width()
    spine.readout.setText("x" * 500)
    qt_app.processEvents()
    assert spine.minimumSizeHint().width() == needed


def test_dragging_selects_a_range(spine, qt_app):
    spine.set_rows(rows(created=range(10)))
    qt_app.processEvents()
    chart, bins = spine.chart, spine.bins()
    left = chart.bin_rect(0).center().toPoint()
    right = chart.bin_rect(len(bins) - 1).center().toPoint()
    QTest.mousePress(chart, Qt.MouseButton.LeftButton, pos=right)
    QTest.mouseMove(chart, left)
    QTest.mouseRelease(chart, Qt.MouseButton.LeftButton, pos=left)
    assert spine.emitted == [TimeFilter(
        "created", bins[0][0], bins[-1][1] - timedelta(seconds=1))]
    assert "10 files" in spine.readout.text()


def test_no_dated_files_is_one_line_without_bars(spine):
    spine.set_rows(rows(undated=3))
    assert spine.chart.isHidden()
    assert spine.message.text() == "No file in this case has a created or modified date."
    spine.set_rows([])
    assert spine.message.text() == "No files yet."


def test_a_range_that_does_not_filter_here_offers_the_files(spine):
    spine.set_rows(rows(created=range(4)))
    spine.set_filtering(False)
    assert spine.show_button.isHidden()
    spine.set_filter(TimeFilter("created", BASE, BASE + timedelta(hours=1)))
    assert not spine.show_button.isHidden()
    spine.set_filtering(True)
    assert spine.show_button.isHidden()
    assert "2 files" in spine.readout.text()


def test_error_offers_a_retry(spine):
    spine.set_loading()
    assert spine.message.text() == "Loading file times"
    tried = []
    spine.set_error("database is locked", lambda: tried.append(True))
    assert "database is locked" in spine.message.text()
    spine.retry_button.click()
    assert tried == [True]


def test_ten_thousand_rows_stay_quick(spine, qt_app):
    many = rows(created=[i / 60 for i in range(10_000)])
    started = time.perf_counter()
    spine.set_rows(many)
    spine.grab()
    assert time.perf_counter() - started < 0.5


# ------------------------------------------------------------------ the loader

@pytest.fixture
def database(case_factory, monkeypatch):
    from app.db import session as db

    factory = case_factory()
    engine = factory.session.get_bind()
    monkeypatch.setattr(db, "_engine", engine)
    monkeypatch.setattr(db, "_session_factory",
                        sessionmaker(bind=engine, expire_on_commit=False, autoflush=False))
    return factory


def test_a_result_from_before_reset_is_never_delivered(qt_app, database):
    loader = CaseLoader()
    got, failed = [], []
    loader.load("a", lambda session: "old", got.append, failed.append)
    loader.reset()
    loader.load("a", lambda session: "first", got.append, failed.append)
    loader.load("a", lambda session: "newest", got.append, failed.append)
    loader.load("b", lambda session: "cancelled", got.append, failed.append)
    loader.cancel("b")
    wait_for(qt_app, lambda: not loader.busy())
    assert got == ["newest"]
    assert failed == []
    loader.shutdown()


def test_a_failure_is_reported_and_a_retry_loads(qt_app, database):
    loader = CaseLoader()
    got, failed, attempts = [], [], []

    def fn(session):
        attempts.append(session)
        if len(attempts) == 1:
            raise RuntimeError("database is locked")
        return "ok"

    loader.load("a", fn, got.append, failed.append)
    wait_for(qt_app, lambda: not loader.busy())
    assert failed == ["database is locked"]
    loader.load("a", fn, got.append, failed.append)
    wait_for(qt_app, lambda: not loader.busy())
    assert got == ["ok"]
    loader.shutdown()


# ------------------------------------------------------------------ queries

def test_case_times_and_finding_sources(database):
    disk = database.evidence("disk.dd")
    stamp = datetime(2026, 3, 14, 2, 0, tzinfo=UTC)
    dated = database.artifact(disk, "a", "x", created=stamp, modified=None)
    bare = database.artifact(disk, "b", "x")
    database.session.commit()
    times = sorted(SearchService(database.session).case_times(database.case.id))
    assert [key for key, _, _ in times] == [dated.id, bare.id]
    assert times[0][1].hour == 2
    assert times[0][2] is None
    findings = FindingService(database.session)
    assert findings.source_artifact_ids(database.case.id) == set()
    finding = findings.create_finding(database.case.id, "t", "d", database.user)
    findings.link_artifact(finding.id, dated.id, actor=database.user)
    database.session.commit()
    assert findings.source_artifact_ids(database.case.id) == {dated.id}


# ------------------------------------------------------------------ the shell

@pytest.fixture
def nav(qt_app, database):
    disk = database.evidence("disk.dd")
    for i in range(4):
        database.artifact(
            disk, f"f{i}", "x",
            created=(BASE + timedelta(hours=i)).astimezone(UTC))
    database.artifact(disk, "undated", "x")
    database.session.commit()
    window = QMainWindow()
    controller = NavigationController(window)
    controller.factory = database
    controller._current_user = database.user
    yield controller
    controller.shutdown()
    window.deleteLater()


def open_case(qt_app, nav):
    case = nav.factory.case
    shell = nav.case_shell
    shell.set_case_context(CaseContext(case.id, case.case_id, case.title, "open", "medium", "T"))
    wait_for(qt_app, lambda: not shell.loader.busy())
    return shell


def names(page):
    return sorted(row["artifact"].name for row in page.table_model._search_results)


def two_files() -> TimeFilter:
    return TimeFilter("created", BASE, BASE + timedelta(hours=1))


def test_one_range_is_shared_by_the_spine_and_files(qt_app, nav):
    shell = open_case(qt_app, nav)
    shell.show_page_by_key("artifacts")
    wait_for(qt_app, lambda: not shell.loader.busy())
    shell.spine.range_changed.emit(two_files())
    wait_for(qt_app, lambda: not shell.loader.busy())
    page = shell.artifacts_page
    assert shell.time_filter == two_files()
    assert page.time_filter() == two_files()
    assert names(page) == ["f0", "f1"]
    page.date_preset.setCurrentIndex(page.date_preset.findData("undated"))
    wait_for(qt_app, lambda: not shell.loader.busy())
    assert shell.time_filter == TimeFilter("created", undated=True)
    assert shell.spine.time_filter() == shell.time_filter
    assert names(page) == ["undated"]
    open_case(qt_app, nav)  # a refresh of the same case keeps the range
    assert shell.time_filter == page.time_filter() == TimeFilter("created", undated=True)
    from app.cases.service import CaseService

    other = CaseService(nav.factory.session).create_case(
        "CASE-OTHER", "Other", None, None, "medium", nav.factory.user)
    nav.factory.session.commit()
    shell.set_case_context(
        CaseContext(other.id, other.case_id, other.title, "open", "medium", "T"))
    wait_for(qt_app, lambda: not shell.loader.busy())
    assert shell.time_filter is None
    assert shell.spine.time_filter() is None
    assert page.time_filter() is None


def test_the_chip_for_undated_files_lists_them(qt_app, nav):
    shell = open_case(qt_app, nav)
    shell.spine.undated_chip.click()
    wait_for(qt_app, lambda: not shell.loader.busy())
    assert shell.pages_stack.currentWidget() is shell.artifacts_page
    assert names(shell.artifacts_page) == ["undated"]


def test_other_pages_mark_sources_and_offer_the_files(qt_app, nav):
    factory = nav.factory
    findings = FindingService(factory.session)
    finding = findings.create_finding(factory.case.id, "t", "d", factory.user)
    source = next(iter(SearchService(factory.session).case_times(factory.case.id)))[0]
    findings.link_artifact(finding.id, source, actor=factory.user)
    factory.session.commit()
    shell = open_case(qt_app, nav)
    for key in ("ai", "findings", "overview"):
        shell.show_page_by_key(key)
        shell.spine.range_changed.emit(two_files())
        assert not shell.spine.show_button.isHidden(), key
        assert shell.pages_stack.currentWidget() is shell._pages_by_key[key]
    shell.show_page_by_key("findings")
    shell.findings_page.table_view.selectRow(0)
    assert shell.spine.marks() == {source}
    shell.show_page_by_key("ai")
    assert shell.spine.marks() == set()
    shell.ai_page.citation_panel.set_citations([{"db_id": source, "name": "f0"}])
    assert shell.spine.marks() == {source}
    shell.spine.show_button.click()
    wait_for(qt_app, lambda: not shell.loader.busy())
    assert shell.pages_stack.currentWidget() is shell.artifacts_page
    assert names(shell.artifacts_page) == ["f0", "f1"]
    assert shell.spine.show_button.isHidden()


def test_ask_ai_says_the_range_does_not_limit_it(qt_app, nav):
    shell = open_case(qt_app, nav)
    page = shell.ai_page
    assert page.range_note.isHidden()
    shell.spine.range_changed.emit(two_files())
    assert not page.range_note.isHidden()
    assert page.range_note.text() == "The time range does not limit what Ask AI searches"
    shell.spine.range_changed.emit(None)
    assert page.range_note.isHidden()
    import inspect

    from app.ui.pages.ai_analysis_page import AskWorker

    assert "time" not in " ".join(inspect.signature(AskWorker.__init__).parameters)


def test_the_files_list_loads_off_the_window_thread(qt_app, nav, monkeypatch):
    from sqlalchemy import text

    factory = nav.factory
    factory.session.execute(text("""
        WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 10000)
        INSERT INTO artifacts (case_id, evidence_id, artifact_id, name, artifact_type,
                               source_path, index_status, created_at, updated_at)
        SELECT case_id, evidence_id, 'BULK-' || i, 'bulk' || i, artifact_type,
               source_path, index_status, created_at, updated_at
        FROM n, (SELECT * FROM artifacts LIMIT 1)
    """))
    factory.session.commit()
    shell = open_case(qt_app, nav)
    shell.show_page_by_key("overview")
    shell.artifacts_page._populate([], [])
    started = time.perf_counter()
    shell.show_page_by_key("artifacts")
    assert time.perf_counter() - started < 0.5
    assert "Loading" in shell.artifacts_page.empty_results.text()
    wait_for(qt_app, lambda: not shell.loader.busy(), 30)
    assert shell.artifacts_page.table_model.rowCount() == 10_005

    def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(SearchService, "list_case_artifacts", broken)
    shell.show_page_by_key("artifacts")
    wait_for(qt_app, lambda: not shell.loader.busy())
    page = shell.artifacts_page
    assert "database is locked" in page.empty_results.text()
    assert not page.retry_button.isHidden()
    monkeypatch.undo()
