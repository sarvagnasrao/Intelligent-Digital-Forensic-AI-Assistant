"""Defects found while rehearsing the demo case; each one once stopped or misled it."""
import asyncio
import time
from types import SimpleNamespace

import pytest


def test_search_client_works_in_a_new_event_loop_each_time(case_factory):
    from app.artifacts.service import SearchService

    service = SearchService(case_factory().session)
    clients = []

    async def use():
        clients.append(service.client)
        assert service.client is clients[-1]

    for _ in range(3):
        asyncio.run(use())
    assert len({id(client) for client in clients}) == 3


@pytest.mark.parametrize("query, expected", [
    ("kf-q4-4411 AND filedrop", '"kf-q4-4411" AND filedrop'),
    ("TX-SIGN*", '"TX-SIGN"*'),
    ("phone (backup)", "phone AND ( backup )"),
    ('"blue house" OR a@b.test', '"blue house" OR "a@b.test"'),
    ("NEAR(alpha beta, 10)", "NEAR(alpha beta, 10)"),
    ("(alpha OR bravo) NOT charlie", "( alpha OR bravo ) NOT charlie"),
])
def test_boolean_queries_accept_references_and_addresses(query, expected):
    import sqlite3

    from app.artifacts.service import build_fts_query

    assert build_fts_query(query) == expected
    database = sqlite3.connect(":memory:")
    database.execute("CREATE VIRTUAL TABLE t USING fts5(body)")
    database.execute("SELECT * FROM t WHERE t MATCH ?", (expected,)).fetchall()


@pytest.mark.parametrize("pattern", [r"(\w+\s?)+$", "(.*)*x", "(a+)+$", ".*.*.*.*.*=.*"])
def test_a_regex_that_could_freeze_the_window_is_refused(case_factory, pattern):
    from app.artifacts.service import SearchError, SearchService

    factory = case_factory()
    factory.artifact(factory.evidence(), "a.txt", "word " * 2000)
    started = time.monotonic()
    with pytest.raises(SearchError, match="very long time"):
        asyncio.run(SearchService(factory.session).regex_search(factory.case.id, pattern))
    assert time.monotonic() - started < 2


@pytest.mark.parametrize("pattern", [
    r"TX-SIGN-\d+", r"(\d{1,3}\.){3}\d{1,3}", r"[\w.+-]+@[\w.-]+", r"(?:[a-z0-9-]+\.)+test",
])
def test_ordinary_regexes_still_run(case_factory, pattern):
    from app.artifacts.service import SearchService

    factory = case_factory()
    factory.artifact(factory.evidence(), "a.txt", "TX-SIGN-2201 203.0.113.45 meera@swifthaul.example.test")
    found = asyncio.run(SearchService(factory.session).regex_search(factory.case.id, pattern))
    assert len(found) == 1


def test_duplicate_case_id_is_explained(case_factory):
    from app.cases.service import CaseService

    factory = case_factory()
    with pytest.raises(ValueError, match="already in use"):
        CaseService(factory.session).create_case("CASE-1", "Again", None, None, "high", factory.user)


def test_examination_starts_on_the_full_pass(qt_app):
    from app.examination.models import ExaminationOperation
    from app.examination.service import ExaminationService
    from app.ui.pages.examination_page import NewExamJobDialog

    operations = ExaminationService.get_supported_operations(SimpleNamespace())
    dialog = NewExamJobDialog([], operations=operations)
    assert dialog.operation_combo.currentData() == ExaminationOperation.FULL_EXAMINATION


def test_usb_serial_number_written_with_a_space_is_found():
    from app.analysis.extractors import _DEVICE_ID_RE

    assert _DEVICE_ID_RE.search("Serial Number: 4C530001230814115423").group(1) == "4C530001230814115423"


def test_loose_source_labels_become_checkable():
    from worker.main import normalise_source_labels

    assert normalise_source_labels("Copied (Source 3). Sent (Sources 1 and 4).") == (
        "Copied [Source 3]. Sent [Source 1, 4]."
    )
    assert normalise_source_labels("(see Source code)") == "(see Source code)"


def test_stopping_an_answer_ends_the_model_call():
    from worker import main

    ended = []

    async def model():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            ended.append(True)
            raise

    async def scenario():
        running = asyncio.create_task(main._run_generation("r1", model()))
        await asyncio.sleep(0.05)
        assert (await main.cancel_generation("r1"))["cancelled"]
        with pytest.raises(main.OllamaError, match="stopped"):
            await running
        assert not (await main.cancel_generation("r1"))["cancelled"]

    asyncio.run(scenario())
    assert ended == [True]


@pytest.mark.parametrize("question, about_the_case", [
    ("What happened to the Q4 pricing workbook on 14 October 2026?", True),
    ("Who is Meera Iyer?", True),
    ("Which files mention the bonus?", True),
    ("hello", False),
    ("Hi, how are you?", False),
    ("What can you do?", False),
    ("thanks, I understand", False),
])
def test_auto_mode_looks_up_case_questions(question, about_the_case):
    from app.ui.pages.ai_analysis_page import AIAnalysisPage as Page

    found = Page.CASE_TOPIC_TERMS.search(question) or Page.CASE_DETAIL.search(question)
    assert bool(found) is about_the_case


def test_interrupted_analysis_can_be_retried(case_factory):
    from sqlalchemy import inspect

    from app.analysis.models import AnalysisJob, AnalysisJobStatus
    from app.analysis.service import AnalysisService

    factory = case_factory()
    job = AnalysisJob(job_id="ANL-1", case_id=factory.case.id, status=AnalysisJobStatus.RUNNING)
    for column in inspect(AnalysisJob).columns:
        if not column.nullable and column.default is None and column.server_default is None \
                and getattr(job, column.key) is None and not column.primary_key:
            setattr(job, column.key, factory.user.id)
    factory._add(job)
    service = AnalysisService(factory.session)
    assert service.mark_interrupted_jobs() == 1
    assert job.status == AnalysisJobStatus.INTERRUPTED
    assert service.retry(job.id, factory.case.id, factory.user)


def test_background_reading_gives_way_to_a_question():
    from app.ai import priority
    from app.analysis.llm import AnalysisLLM

    log = []

    class Client:
        def __init__(self):
            self.stopped = asyncio.Event()

        async def post(self, url, json=None, timeout=None):
            if url.endswith("/cancel"):
                log.append("cancel")
                self.stopped.set()
                asyncio.get_running_loop().call_later(0.3, priority.end_question)
                return None
            log.append("ask")
            if log.count("ask") == 1:
                await self.stopped.wait()
                return "abandoned"
            return "answer"

    async def scenario():
        llm = AnalysisLLM(SimpleNamespace(worker=SimpleNamespace(url="http://worker")))
        asyncio.get_running_loop().call_later(0.1, priority.begin_question)
        return await llm._post(Client(), {"provider": "ollama"})

    assert asyncio.run(asyncio.wait_for(scenario(), 10)) == "answer"
    assert log == ["ask", "cancel", "ask"]
