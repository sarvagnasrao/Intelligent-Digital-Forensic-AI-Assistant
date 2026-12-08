"""The identifier filter and the line above the result list."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.artifacts.filters import IdentifierFilter, headline
from app.artifacts.models import EntityType
from app.artifacts.service import SearchService
from app.db.session import _FTS_TABLE_SQL, _FTS_TRIGGER_SQL

EMAIL = IdentifierFilter(EntityType.EMAIL, "x@y.com", "x@y.com")


@pytest.fixture
def factory(case_factory):
    factory = case_factory()
    with factory.session.get_bind().begin() as connection:
        connection.execute(text(_FTS_TABLE_SQL))
        for statement in _FTS_TRIGGER_SQL:
            connection.execute(text(statement))
    return factory


def run(coroutine):
    return asyncio.run(coroutine)


def test_identifier_lists_only_files_with_the_stored_entity(factory):
    disk = factory.evidence("disk.dd")
    first = factory.artifact(disk, "a.txt", "x@y.com")
    second = factory.artifact(disk, "b.txt", "x@y.com")
    factory.artifact(disk, "c.txt", "mentions x@y.com but nothing was extracted")
    other = factory.artifact(disk, "d.txt", "z@y.com")
    for artifact in (first, second):
        factory.entity(artifact, EntityType.EMAIL, "x@y.com")
    factory.entity(other, EntityType.EMAIL, "z@y.com")
    service = SearchService(factory.session)

    ids = service.artifact_ids_for_identifier(factory.case.id, EMAIL)
    listed = service.list_case_artifacts(factory.case.id, identifier=EMAIL)

    assert ids == {first.id, second.id}
    assert [row["artifact"].name for row in listed] == ["a.txt", "b.txt"]


def test_identifier_ignores_removed_evidence(factory):
    kept = factory.evidence("kept.dd")
    gone = factory.evidence("gone.dd")
    stays = factory.artifact(kept, "kept.txt")
    leaves = factory.artifact(gone, "gone.txt")
    for artifact in (stays, leaves):
        factory.entity(artifact, EntityType.EMAIL, "x@y.com")
    gone.removed_at = datetime.now(UTC)
    factory.session.commit()
    service = SearchService(factory.session)

    assert service.artifact_ids_for_identifier(factory.case.id, EMAIL) == {stays.id}
    listed = service.list_case_artifacts(factory.case.id, identifier=EMAIL)
    assert [row["artifact"].name for row in listed] == ["kept.txt"]


@pytest.mark.parametrize(
    ("count", "query", "mode", "identifier", "capped", "regex", "expected"),
    [
        (3, "", "Keyword", EMAIL, False, False, "3 files mention x@y.com"),
        (3, "x", "Keyword", None, False, False, "3 files mention x"),
        (50, "x", "Keyword", None, True, False, "50 results shown"),
        (4, "x", "Semantic", None, False, False, "4 results shown"),
        (4, "x", "Hybrid", None, False, False, "4 results for x"),
        (4, "x+", "Keyword", None, False, True, "4 results for x+"),
        (7, "", "Keyword", None, False, False, "7 files in this case"),
        (1, "x", "Keyword", None, False, False, "1 file mentions x"),
        (1, "x", "Hybrid", None, False, False, "1 result for x"),
        (1, "", "Keyword", None, False, False, "1 file in this case"),
        # Narrowed by an identifier, so "files mention x" would overstate it.
        (2, "x", "Keyword", EMAIL, False, False, "2 results for x"),
    ],
)
def test_headline(count, query, mode, identifier, capped, regex, expected):
    assert headline(
        count, query=query, mode=mode, identifier=identifier,
        capped=capped, regex=regex,
    ) == expected


@pytest.mark.parametrize(("matches", "capped"), [(60, True), (3, False)])
def test_keyword_search_reports_a_capped_list(factory, matches, capped):
    disk = factory.evidence("disk.dd")
    for index in range(matches):
        factory.artifact(disk, f"{index}.txt", "wallet")
    service = SearchService(factory.session)

    run(service.keyword_search(factory.case.id, "wallet"))

    assert service.last_capped is capped


def test_regex_reports_a_capped_scan_even_with_few_matches(factory):
    disk = factory.evidence("disk.dd")
    for index in range(3):
        factory.artifact(disk, f"{index}.txt", "wallet")
    service = SearchService(factory.session)

    run(service.regex_search(factory.case.id, "nothing", scan_limit=2))
    assert service.last_capped is True

    run(service.regex_search(factory.case.id, "wallet"))
    assert service.last_capped is False

    run(service.regex_search(factory.case.id, "wallet", limit=2))
    assert service.last_capped is True


def test_a_new_call_clears_the_capped_flag(factory):
    service = SearchService(factory.session)
    service.last_capped = True
    service.list_case_artifacts(factory.case.id)
    assert service.last_capped is False

    service.last_capped = True
    run(service.keyword_search(factory.case.id, "  "))
    assert service.last_capped is False


def test_hybrid_keeps_the_keyword_cap(factory):
    disk = factory.evidence("disk.dd")
    for index in range(3):
        factory.artifact(disk, f"{index}.txt", "wallet")
    service = SearchService(factory.session)

    async def no_semantic(*_args, **_kwargs):
        service.last_capped = False
        return []

    service.semantic_search = no_semantic
    run(service.hybrid_search(factory.case.id, "wallet", keyword_limit=2))

    assert service.last_capped is True
