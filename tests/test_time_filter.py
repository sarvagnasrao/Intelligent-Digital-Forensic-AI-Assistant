"""One time filter, to the second, on created or modified, in every result path."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, time, timedelta, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QDate, QDateTime, QTime
from sqlalchemy import select, text

import app.util.time as app_time
from app.artifacts.filters import TimeFilter
from app.artifacts.models import IndexStatus
from app.artifacts.service import SearchService
from app.audit.models import AuditEvent
from app.db.session import _FTS_TABLE_SQL, _FTS_TRIGGER_SQL
from app.ui.base import CaseContext
from app.ui.pages.artifacts_search_page import ArtifactsSearchPage, SearchWorker

IST = timezone(timedelta(hours=5, minutes=30))
PATHS = ("list", "keyword", "regex", "semantic", "hybrid")


@pytest.fixture(autouse=True)
def ist(monkeypatch):
    monkeypatch.setattr(app_time, "_DEFAULT_TZ_NAME", "Asia/Kolkata")


def at(clock: str, day: int = 2) -> datetime:
    return datetime.combine(datetime(2026, 1, day).date(), time.fromisoformat(clock), IST)


@pytest.fixture
def case(case_factory, monkeypatch):
    factory = case_factory()
    with factory.session.get_bind().begin() as connection:
        connection.execute(text(_FTS_TABLE_SQL))
        for statement in _FTS_TRIGGER_SQL:
            connection.execute(text(statement))
    disk = factory.evidence("disk.dd")

    def add(name, created=None, modified=None):
        # Stored as the database stores it: UTC without an offset.
        stored = [value.astimezone(UTC) if value else None for value in (created, modified)]
        artifact = factory.artifact(
            disk, name, "needle", created=stored[0], modified=stored[1]
        )
        artifact.index_status = IndexStatus.INDEXED
        return artifact

    factory.add = add
    for name, clock in (("a", "09:59:59"), ("b", "10:00:00"), ("c", "11:00:00"),
                        ("d", "11:00:01")):
        add(name, created=at(clock))
    add("m", modified=at("10:30:00"))
    add("none")
    factory.session.commit()

    service = SearchService(factory.session)

    async def embedding(_text):
        return [0.1]

    async def post(*_args, **_kwargs):
        ids = factory.session.execute(text("SELECT artifact_id FROM artifacts")).scalars().all()
        hits = [{"score": 0.5, "payload": {"artifact_id": i, "text": "needle"}} for i in ids]
        return SimpleNamespace(status_code=200, json=lambda: {"result": hits})

    monkeypatch.setattr(service, "_get_embedding", embedding)
    monkeypatch.setattr(SearchService, "client", property(lambda self: SimpleNamespace(post=post)))
    factory.service = service
    return factory


def run(case, path, time_filter):
    service, case_id = case.service, case.case.id
    if path == "list":
        rows = service.list_case_artifacts(case_id, time_filter=time_filter)
    elif path == "keyword":
        rows = asyncio.run(service.keyword_search(case_id, "needle", time_filter=time_filter))
    elif path == "regex":
        rows = asyncio.run(service.keyword_search(
            case_id, "need", regex=True, time_filter=time_filter))
    elif path == "semantic":
        rows = asyncio.run(service.semantic_search(case_id, "needle", time_filter=time_filter))
    else:
        rows = asyncio.run(service.hybrid_search(case_id, "needle", time_filter=time_filter))
    return sorted(row["artifact"].name for row in rows)


TEN_TO_ELEVEN = {"start": at("10:00:00"), "end": at("11:00:00")}


@pytest.mark.parametrize("path", PATHS)
def test_bounds_are_inclusive_to_the_second(case, path):
    assert run(case, path, TimeFilter("created", **TEN_TO_ELEVEN)) == ["b", "c"]


@pytest.mark.parametrize("path", PATHS)
def test_modified_uses_modified_time(case, path):
    assert run(case, path, TimeFilter("modified", **TEN_TO_ELEVEN)) == ["m"]


@pytest.mark.parametrize("path", PATHS)
def test_undated_selects_only_files_lacking_the_field(case, path):
    assert run(case, path, TimeFilter("created", undated=True)) == ["m", "none"]
    assert run(case, path, TimeFilter("modified", undated=True, **TEN_TO_ELEVEN)) == [
        "a", "b", "c", "d", "none",
    ]


@pytest.mark.parametrize("path", PATHS)
def test_a_value_stored_without_a_fraction_is_on_the_bound(case, path):
    case.session.execute(
        text("UPDATE artifacts SET created_time = '2026-01-02 04:30:00' WHERE name = 'a'")
    )
    case.session.commit()
    assert run(case, path, TimeFilter("created", **TEN_TO_ELEVEN)) == ["a", "b", "c"]


def test_local_bounds_are_compared_in_utc(case):
    case.add("late", created=datetime(2026, 1, 1, 19, 0, tzinfo=UTC))
    case.session.commit()
    half_past_midnight = TimeFilter("created", at("00:00:00"), at("01:00:00"))
    assert run(case, "list", half_past_midnight) == ["late"]
    assert half_past_midnight.sql_bounds() == (
        "2026-01-01 18:30:00", "2026-01-01 19:30:00.999999",
    )


def test_only_the_two_time_columns_can_be_named():
    with pytest.raises(ValueError, match="created or modified"):
        TimeFilter("name")


# ---------------------------------------------------------------- the Files page

def make_page(case):
    page = ArtifactsSearchPage(nav=SimpleNamespace(get_current_user=lambda: case.user))
    page.set_search_service(case.service)
    page.set_case_context(CaseContext(case.case.id, "CASE-1", "Case", "open", "normal", "T"))
    return page


def names(page):
    return sorted(row["artifact"].name for row in page.table_model._search_results)


def choose(page, key):
    page.date_preset.setCurrentIndex(page.date_preset.findData(key))


def test_preset_and_custom_dates_are_local_days(qt_app, case):
    page = make_page(case)
    assert page.time_filter() is None
    choose(page, "today")
    today = QDate.currentDate().toPython()
    assert page.time_filter() == TimeFilter(
        "created", datetime.combine(today, time.min, IST),
        datetime.combine(today, time(23, 59, 59), IST),
    )
    choose(page, "custom")
    page.date_from.setDate(QDate(2026, 1, 3))
    page.date_to.setDate(QDate(2026, 1, 2))  # backwards is put in order
    chosen = page.time_filter()
    assert chosen.start == at("23:59:59")
    assert chosen.end == at("00:00:00", day=3)
    page.close()


def test_the_chip_offers_created_or_modified_and_applies_at_once(qt_app, case):
    page = make_page(case)
    assert [page.date_field.itemData(i) for i in range(page.date_field.count())] == [
        "created", "modified",
    ]
    assert page.date_field.isHidden()
    seen = []
    page.time_filter_changed.connect(seen.append)
    choose(page, "custom")
    assert not page.date_field.isHidden()
    page.date_from.setDateTime(QDateTime(QDate(2026, 1, 2), QTime(10, 0, 0)))
    page.date_to.setDateTime(QDateTime(QDate(2026, 1, 2), QTime(11, 0, 0)))
    assert names(page) == ["b", "c"]
    page.date_field.setCurrentIndex(1)
    assert names(page) == ["m"]
    assert seen[-1] == TimeFilter("modified", **TEN_TO_ELEVEN)
    page.close()


def test_no_date_applies_undated_and_the_headline_matches(qt_app, case):
    page = make_page(case)
    seen = []
    page.time_filter_changed.connect(seen.append)
    choose(page, "undated")
    assert seen[-1] == TimeFilter("created", undated=True)
    assert names(page) == ["m", "none"]
    assert page.headline_label.text() == "2 files match these filters"
    page._show_all_artifacts()
    assert seen[-1] is None
    assert len(names(page)) == 6
    page.close()


def test_a_range_given_from_outside_is_shown_and_applied_without_an_echo(qt_app, case):
    page = make_page(case)
    seen = []
    page.time_filter_changed.connect(seen.append)
    chosen = TimeFilter("created", **TEN_TO_ELEVEN)
    page.set_time_filter(chosen)
    assert page.time_filter() == chosen
    assert page.date_preset.currentData() == "custom"
    assert names(page) == ["b", "c"]
    page.set_time_filter(None)
    assert page.date_preset.currentData() == "any"
    assert len(names(page)) == 6
    assert seen == []
    page.close()


def test_a_search_records_field_start_and_end(qt_app, case, monkeypatch):
    class Inline:
        """Run the search where it is started, so the audit row exists at once."""

        def __new__(cls):
            from PySide6.QtCore import QThread

            thread = QThread()
            thread.start = thread.started.emit
            return thread

    monkeypatch.setattr("app.ui.pages.artifacts_search_page.QThread", Inline)
    # Moved to a thread that never starts, the worker would never run.
    monkeypatch.setattr(SearchWorker, "moveToThread", lambda self, thread: None)
    page = make_page(case)
    page.set_time_filter(TimeFilter("modified", **TEN_TO_ELEVEN))
    page.query_edit.setText("needle")
    page._on_search()
    event = case.session.execute(
        select(AuditEvent).where(AuditEvent.event_type == "search")
    ).scalars().one()
    details = json.loads(event.details_json)
    assert details["field"] == "modified"
    assert details["start"] == "2026-01-02T10:00:00+05:30"
    assert details["end"] == "2026-01-02T11:00:00+05:30"
    assert details["undated"] is False
    assert names(page) == ["m"]
    page.close()
