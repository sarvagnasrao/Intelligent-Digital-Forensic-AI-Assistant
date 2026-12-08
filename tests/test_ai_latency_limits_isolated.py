import asyncio

import pytest

from app.ui.pages import ai_analysis_page
from app.ui.pages.ai_analysis_page import AskWorker, _interactive_output_limit
from worker.main import GenerateRequest, generate


def test_interactive_limit_is_configurable(monkeypatch):
    monkeypatch.delenv("IDFA_AI_INTERACTIVE_MAX_TOKENS", raising=False)
    assert _interactive_output_limit(2048) == 2048
    assert _interactive_output_limit(300) == 300
    monkeypatch.setenv("IDFA_AI_INTERACTIVE_MAX_TOKENS", "1024")
    assert _interactive_output_limit(2048) == 1024


# 2048 context - 512 output - 800 overhead = 736 tokens, at 3.5 characters each.
BUDGET = 2576


def run_generate(monkeypatch, sizes, mode="analysis"):
    prompts = []

    async def model(prompt, **kwargs):
        prompts.append(prompt)
        return "answer [Source 1]"

    monkeypatch.setattr("worker.main.call_ollama", model)
    passages = [
        {"artifact_id": f"A{n}", "content_text": "§" * size,
         "passage_start": 0, "passage_end": size}
        for n, size in enumerate(sizes, 1)
    ]
    result = asyncio.run(generate(GenerateRequest(
        case_id=1, question="synthetic", context_window_tokens=2048,
        max_tokens=512, context_artifacts=passages, mode=mode,
    )))
    assert result.success, result.error
    return result, prompts[0]


def test_one_oversized_passage_is_shortened_to_the_budget(monkeypatch):
    result, prompt = run_generate(monkeypatch, [10000])
    (citation,) = result.citations
    assert citation["passage_end"] - citation["passage_start"] == BUDGET
    assert prompt.count("§") == BUDGET


@pytest.mark.parametrize(("sizes", "used"), [
    ([1000, 1000, 100000], [(1, 1000), (2, 1000)]),
    ([100000, 1000], [(1, BUDGET)]),
    ([1000, 100000, 100], [(1, 1000)]),
])
def test_whole_passages_in_rank_order_until_one_does_not_fit(monkeypatch, sizes, used):
    result, prompt = run_generate(monkeypatch, sizes)
    assert [(c["source_number"], c["passage_end"]) for c in result.citations] == used
    assert prompt.count("§") == sum(size for _, size in used)


@pytest.mark.parametrize("mode", ["raw", "conversation"])
def test_raw_and_conversation_prompts_carry_no_passages(monkeypatch, mode):
    _result, prompt = run_generate(monkeypatch, [10000], mode)
    assert "§" not in prompt


def test_app_guidance_asks_only_for_source_labels(config_home, monkeypatch):
    sent = []

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json):
            sent.append(json)
            return type("R", (), {
                "status_code": 200,
                "json": lambda self: {"success": True, "answer": "a", "citations": []},
            })()

    monkeypatch.setattr(ai_analysis_page.httpx, "Client", Client)
    AskWorker(1, "q", 1)._generate([])
    guidance = sent[0]["grounding_guidance"]
    assert "artifact ID" not in guidance
    assert "offset" not in guidance
    assert "untrusted" in guidance


def test_result_counts_retrieved_but_cites_only_used(config_home, monkeypatch):
    worker = AskWorker(1, "needle", 1, provider="ollama")
    retrieved = [
        {"context": {"artifact_id": key, "content_text": "x"},
         "citation": {"artifact_id": key}}
        for key in ("A1", "A2")
    ]
    monkeypatch.setattr("app.db.session.get_session_factory", lambda: lambda: None)
    monkeypatch.setattr(worker, "_retrieve", lambda session: retrieved)
    monkeypatch.setattr(
        worker, "_generate", lambda *a, **k: ("a", [{"artifact_id": "A1", "source_number": 1}])
    )
    results = []
    worker.finished.connect(results.append)
    worker.run()
    assert results[0]["sources_retrieved"] == 2
    assert [c["artifact_id"] for c in results[0]["citations"]] == ["A1"]
