"""Splitting an AI answer into sentences that can be checked against sources."""
from datetime import UTC, datetime

import pytest

from app.ai.claims import ask_next, split_claims
from app.analysis.service import AnalysisService
from app.artifacts.models import EntityType

CORPUS = [
    "A was sent [Source 1]. B followed [Source 2]. Nothing else is known.",
    "- first point [Source 1]\n- second point\n  continued here\n\n"
    "1. numbered [Source 2]\n2) other\n",
    "# Heading\n\n| a | b |\n|---|---|\n| 1 | [Source 1] |\n\nDone [Source 3].",
    "Code:\n```\nrm -rf x. Yes [Source 1]\n```\nThen [Source 2].",
    "Seen [Source 1].\n\nWarning: The model stopped. This answer is incomplete.",
    "Line one [Source 1].\r\n\r\n* Line two.\r\n",
    "Überweisung an Zoë [Source 1]. Дата неизвестна. 支付 [Source 2] next",
    "\n\n   [Source 1]\n```\nunclosed fence",
]


@pytest.mark.parametrize("reply", CORPUS)
def test_nothing_lost(reply):
    parts = split_claims(reply, {1, 2, 3})
    assert parts
    assert "".join(part.text for part in parts) == reply


def kinds(reply, sources=frozenset({1, 2, 3})):
    return [(p.text.strip(), p.kind, p.sources) for p in split_claims(reply, set(sources))]


def test_a_labelled_sentence_is_a_claim():
    assert kinds("A was sent [Source 2].") == [("A was sent [Source 2].", "claim", (2,))]
    assert kinds("Both agree [Source 1, 3].") == [("Both agree [Source 1, 3].", "claim", (1, 3))]


def test_a_label_after_the_full_stop_belongs_to_that_sentence():
    assert kinds("A was sent. [Source 1] B followed.") == [
        ("A was sent. [Source 1]", "claim", (1,)),
        ("B followed.", "unsourced", ()),
    ]


@pytest.mark.parametrize("reply", [
    "e.g. file v1.2.txt was opened [Source 1].",
    "Traffic went to 10.0.0.1 from the host [Source 1].",
    "Mr. Rao saw it, e.g. Alice did too [Source 1].",
])
def test_dots_inside_a_sentence_do_not_split_it(reply):
    assert len(split_claims(reply, {1})) == 1


def test_an_unknown_source_number_is_not_support():
    assert kinds("Real [Source 1]. Invented [Source 7].", {1, 2})[1] == (
        "Invented [Source 7].", "unsourced", (),
    )


@pytest.mark.parametrize("block", [
    "| a [Source 1] | b |\n", "```\nx [Source 1]\n```\n", "Warning: see [Source 1].\n",
])
def test_tables_code_and_warnings_are_never_claims(block):
    parts = split_claims("Seen [Source 2].\n\n" + block, {1, 2})
    assert [p.kind for p in parts] == ["claim", "other"]


def test_nothing_checkable_means_show_the_whole_answer():
    assert split_claims("No labels here. None at all.", {1}) == []
    assert split_claims("Labelled [Source 1].", set()) == []
    assert split_claims("Only invented [Source 9].", {1}) == []
    assert split_claims("", {1}) == []


def test_ask_next_uses_up_to_three_identifiers():
    assert ask_next([]) == []
    assert ask_next(["x", "y", "z", "w"]) == [
        "Which files mention x, and what do they say about it?",
        "What happened around y, in time order?",
        "What else is connected to z?",
    ]


def test_top_identifiers_ranks_by_files_among_those_given(case_factory):
    case = case_factory()
    disk = case.evidence("disk.dd")
    one, two, three = (case.artifact(disk, f"{n}.txt") for n in (1, 2, 3))
    gone = case.evidence("gone.dd")
    removed = case.artifact(gone, "gone.txt")
    for artifact in (one, two):
        case.entity(artifact, EntityType.EMAIL, "b@x.com")
    case.entity(one, EntityType.EMAIL, "b@x.com")  # twice in one file counts once
    case.entity(one, EntityType.URL, "a.example")
    case.entity(one, EntityType.FILE_PATH, "/tmp/p")
    case.entity(two, EntityType.TIMESTAMP, "2026-01-01")
    case.entity(three, EntityType.EMAIL, "not-asked@x.com")
    case.entity(removed, EntityType.EMAIL, "gone@x.com")
    gone.removed_at = datetime.now(UTC)
    case.session.commit()

    service = AnalysisService(case.session)
    ids = [one.id, two.id, removed.id]
    assert service.top_identifiers(case.case.id, ids) == ["b@x.com", "a.example"]
    assert service.top_identifiers(case.case.id, ids, limit=1) == ["b@x.com"]
    assert service.top_identifiers(case.case.id, []) == []


def test_a_value_in_nearly_every_file_is_not_suggested(case_factory):
    case = case_factory()
    disk = case.evidence("disk.dd")
    files = [case.artifact(disk, f"{n}.txt") for n in range(12)]
    for artifact in files:
        case.entity(artifact, EntityType.EMAIL, "everywhere@x.com")
    case.entity(files[0], EntityType.EMAIL, "rare@x.com")

    service = AnalysisService(case.session)
    assert service.top_identifiers(case.case.id, [files[0].id, files[1].id]) == ["rare@x.com"]
