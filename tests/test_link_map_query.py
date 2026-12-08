"""The link map names one identifier, the files holding it and what it links to."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.analysis.relationships import RelationshipSettings, hub_limit
from app.analysis.service import AnalysisService
from app.artifacts.filters import TimeFilter
from app.artifacts.models import EntityType


@pytest.fixture
def case(case_factory):
    factory = case_factory()
    factory.disk = factory.evidence()
    return factory


def _map(case, **kwargs):
    return AnalysisService(case.session).link_map(case.case.id, **kwargs)


def _file(case, name, *values, created=None, text="", kind=EntityType.EMAIL, evidence=None):
    artifact = case.artifact(evidence or case.disk, name, text, created=created)
    return artifact, [case.entity(artifact, kind, value) for value in values]


def _day(day):
    return datetime(2026, 1, day, 12, 0)


def test_hub_limit_is_the_rule_analysis_applies():
    settings = RelationshipSettings()
    assert hub_limit(0, settings) == 8
    assert hub_limit(40, settings) == 20


def test_centre_is_the_identifier_in_most_files_and_stays_put(case):
    _file(case, "a", "busy@x.test", "other@x.test")
    _file(case, "b", "busy@x.test")
    found = _map(case)
    assert found.centre.identifier.normalized_value == "busy@x.test"
    assert found.centre.file_count == 2
    assert found == _map(case)


def test_ties_break_by_value(case):
    _file(case, "a", "zed@x.test", "amy@x.test")
    assert _map(case).centre.identifier.normalized_value == "amy@x.test"


def test_paths_and_times_are_never_the_centre(case):
    for name in "abc":
        artifact, _ = _file(case, name, "c:\\work\\a.txt", kind=EntityType.FILE_PATH)
        case.entity(artifact, EntityType.TIMESTAMP, "2026-01-01")
    assert _map(case) is None
    _file(case, "d", "one@x.test")
    assert _map(case).centre.identifier.normalized_value == "one@x.test"


def test_a_value_in_too_many_files_is_skipped_even_inside_a_range(case):
    for number in range(9):
        _file(case, f"hub{number}", "everywhere@x.test", created=_day(1))
    _file(case, "late", "everywhere@x.test", "rare@x.test", created=_day(20))
    assert _map(case).centre.identifier.normalized_value == "rare@x.test"
    late = TimeFilter("created", start=datetime(2026, 1, 10, tzinfo=UTC))
    assert _map(case, time_filter=late).centre.identifier.normalized_value == "rare@x.test"


def test_files_are_earliest_first_undated_last_and_capped_at_eight(case):
    # Nine of eighteen files is within the hub limit; nine of nine would not be.
    for number in range(9):
        _file(case, f"filler{number}", f"filler{number}@x.test")
    _file(case, "undated-b", "k@x.test")
    _file(case, "undated-a", "k@x.test")
    for day in range(8, 1, -1):
        _file(case, f"day{day}", "k@x.test", created=_day(day))
    found = _map(case)
    assert [f.name for f in found.files] == [f"day{day}" for day in range(2, 9)] + ["undated-a"]
    assert found.more_files == 1
    assert found.centre.file_count == 9
    assert found.centre.first_seen.day == 2
    assert found.centre.last_seen.day == 8


def test_links_are_the_best_four_and_never_rejected(case):
    names = ["a@x.test", "b@x.test", "c@x.test", "d@x.test", "e@x.test", "f@x.test"]
    _, entities = _file(case, "shared", "0centre@x.test", *names)
    _file(case, "again", "0centre@x.test")
    centre, others = entities[0], entities[1:]
    case.relationship(centre, others[0], status="rejected", score=9.0)
    case.relationship(others[1], centre, status="confirmed", score=0.9)
    for other in others[2:]:
        case.relationship(centre, other, score=0.5)
    found = _map(case)
    assert [(link.node.identifier.normalized_value, link.status) for link in found.linked] == [
        ("b@x.test", "confirmed"), ("c@x.test", "pending"),
        ("d@x.test", "pending"), ("e@x.test", "pending"),
    ]
    assert found.more_linked == 1


def test_mention_line_only_when_the_offsets_still_match(case):
    text = "first\nsecond\nmail me@x.test now"
    start = text.index("me@x.test")
    good = case.artifact(case.disk, "good", text, created=_day(1))
    case.entity(good, EntityType.EMAIL, "me@x.test", start, start + 9)
    stale = case.artifact(case.disk, "stale", text, created=_day(2))
    case.entity(stale, EntityType.EMAIL, "me@x.test", 0, 9)
    absent = case.artifact(case.disk, "absent", text, created=_day(3))
    case.entity(absent, EntityType.EMAIL, "me@x.test")
    good.content_hash = "ab" * 32
    case.session.commit()
    files = _map(case).files
    assert [f.mention_line for f in files] == [3, None, None]
    assert files[0].sha256 == "ab" * 32


def test_removed_evidence_and_the_range_limit_what_is_shown(case):
    gone = case.evidence("old.E01")
    _file(case, "gone1", "gone@x.test", evidence=gone)
    _file(case, "gone2", "gone@x.test", evidence=gone)
    _file(case, "early", "kept@x.test", created=_day(1))
    _file(case, "late", "kept@x.test", created=_day(20))
    gone.removed_at = _day(21)
    case.session.commit()
    assert _map(case).centre.identifier.normalized_value == "kept@x.test"
    early = TimeFilter("created", end=datetime(2026, 1, 5, tzinfo=UTC))
    found = _map(case, time_filter=early)
    assert [f.name for f in found.files] == ["early"]
    assert found.centre.file_count == 1


def test_a_case_without_identifiers_has_no_map(case):
    case.artifact(case.disk, "plain", "nothing here")
    assert _map(case) is None
