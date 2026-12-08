"""A search that could not run must say so, and plain questions must find things."""
from __future__ import annotations

import asyncio

import pytest
from test_search import FakeResponse, add_artifact, session  # noqa: F401

from app.artifacts.models import ArtifactType
from app.artifacts.service import (
    SearchError,
    SearchService,
    build_fts_query,
    question_keyword_query,
)


@pytest.fixture
def service(session):  # noqa: F811
    return SearchService(session)


def run(coroutine):
    return asyncio.run(coroutine)


class Client:
    def __init__(self, status=200, hits=()):
        self.status, self.hits = status, list(hits)

    async def post(self, url, json=None, **kwargs):  # noqa: A002
        return FakeResponse(self.status, {"result": self.hits})


def embed_with(monkeypatch, service, value):
    async def embedding(text_value):
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(service, "_get_embedding", embedding)


@pytest.mark.parametrize(
    ("vector", "status"),
    [([], 200), ([0.1], 500), ([0.1], 404), (ConnectionError("refused"), 200)],
)
def test_semantic_search_that_cannot_run_raises(service, monkeypatch, vector, status):
    embed_with(monkeypatch, service, vector)
    service._client = Client(status)

    with pytest.raises(SearchError):
        run(service.semantic_search(1, "invoice"))


def test_semantic_search_with_no_hits_is_still_empty(service, monkeypatch):
    embed_with(monkeypatch, service, [0.1])
    service._client = Client()

    assert run(service.semantic_search(1, "invoice")) == []


def test_hybrid_keeps_keyword_hits_and_warns(session, service, monkeypatch):  # noqa: F811
    add_artifact(session, artifact_id="ART-1", name="invoice.txt", path="/invoice.txt",
                 content="invoice")
    embed_with(monkeypatch, service, ConnectionError("refused"))

    results = run(service.hybrid_search(1, "invoice"))

    assert [r["artifact"].artifact_id for r in results] == ["ART-1"]
    assert "Semantic search did not run" in service.last_warning

    embed_with(monkeypatch, service, [0.1])
    service._client = Client()
    run(service.hybrid_search(1, "invoice"))
    assert service.last_warning is None


def test_type_filter_finds_a_document(session, service):  # noqa: F811
    artifact = add_artifact(session, artifact_id="ART-1", name="plan.docx",
                            path="/plan.docx", content="merger")
    artifact.artifact_type = ArtifactType.DOCUMENT
    session.commit()

    results = run(service.keyword_search(1, "merger", ArtifactType.DOCUMENT))

    assert [r["artifact"].artifact_id for r in results] == ["ART-1"]


def test_lowercase_and_is_an_ordinary_word():
    assert build_fts_query("profit and loss") == '"profit"* "and"* "loss"*'
    assert build_fts_query("profit AND loss") == "profit AND loss"


def test_question_becomes_an_or_of_meaningful_words():
    assert question_keyword_query("Who sent the invoice to Mallory?") == (
        '"sent" OR "invoice" OR "mallory"'
    )
    assert question_keyword_query("What is it?") == ""


def test_hybrid_uses_the_keyword_query_when_given(session, service, monkeypatch):  # noqa: F811
    add_artifact(session, artifact_id="ART-1", name="a.txt", path="/a.txt",
                 content="Mallory paid")
    embed_with(monkeypatch, service, [0.1])
    service._client = Client()
    question = "Did anyone mention Mallory?"

    found = run(service.hybrid_search(
        1, question, keyword_query=question_keyword_query(question)
    ))
    nothing = run(service.hybrid_search(1, "mallory", keyword_query=""))

    assert [r["artifact"].artifact_id for r in found] == ["ART-1"]
    assert nothing == []


def test_search_page_shows_the_warning(qt_app):
    from app.ui.pages.artifacts_search_page import ArtifactsSearchPage

    class Service:
        last_warning = "Semantic search did not run: offline."

    page = ArtifactsSearchPage()
    page.search_service = Service()
    page._active_mode = "Hybrid"
    page._on_search_finished([])
    assert "Semantic search did not run" in page.result_summary.text()

    page._active_mode = "Keyword"
    page._on_search_finished([])
    assert "Semantic" not in page.result_summary.text()
    page.deleteLater()


def test_ai_answer_shows_the_warning(qt_app, monkeypatch):
    from app.ui.pages.ai_analysis_page import AIAnalysisPage

    page = AIAnalysisPage()
    shown: list[str] = []
    monkeypatch.setattr(page, "_add_message", lambda text, is_user: shown.append(text))
    monkeypatch.setattr(page, "_add_ai_response", lambda answer, citations: None)
    monkeypatch.setattr(page, "_save_chat_message", lambda *a, **k: None)
    page._active_request = 7

    page._on_answer({"token": 7, "answer": "ok", "mode": "analysis",
                     "warning": "Semantic search did not run: offline."})

    assert any("Semantic search did not run" in text for text in shown)
    page.deleteLater()
