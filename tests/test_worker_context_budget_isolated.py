"""P01-07 — worker-side AI context containment (isolated).

The real FastAPI app is exercised with a per-launch token and inert model
backends. No Ollama, Qdrant, cloud provider, real case database or real
casework is contacted. The saved unanswerable questions come from the
synthetic ``eval_kit/queries.json`` fixture and are read-only.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import worker.main as worker_main

TOKEN = "context-budget-token-" + "c" * 40
HEADER = {worker_main.WORKER_TOKEN_HEADER: TOKEN}
REPO_ROOT = Path(__file__).resolve().parent.parent


def _artifact(index: int = 1, text: str | None = None, **overrides) -> dict:
    content = text if text is not None else "firewall entry 203.0.113.77 dport=8443"
    item = {
        "artifact_id": f"ART-0001-{index:04d}",
        "name": f"note_{index}.txt",
        "path": f"/cases/note_{index}.txt",
        "artifact_type": "file",
        "content_text": content,
        "passage_start": 100,
        "passage_end": 100 + len(content),
        "retrieval_source": "hybrid",
    }
    item.update(overrides)
    return item


@pytest.fixture
def harness(monkeypatch):
    """Authenticated worker app that records prompts instead of calling AI."""
    calls: dict[str, list[dict]] = {"local": [], "cloud": []}

    async def fake_ollama(prompt: str, **kwargs):
        calls["local"].append({"prompt": prompt, **kwargs})
        return worker_main.GenerationText("synthetic answer")

    async def fake_cloud(prompt: str, **kwargs):
        calls["cloud"].append({"prompt": prompt, **kwargs})
        return worker_main.GenerationText("synthetic cloud answer")

    async def offline_ollama():
        return False, False

    async def offline_qdrant():
        return False

    monkeypatch.setattr(worker_main, "WORKER_TOKEN", TOKEN, raising=False)
    monkeypatch.setattr(worker_main, "WORKER_AUTH_ENABLED", True, raising=False)
    monkeypatch.setattr(worker_main, "call_ollama", fake_ollama)
    monkeypatch.setattr(worker_main, "call_openai_compatible", fake_cloud)
    monkeypatch.setattr(worker_main, "_probe_ollama", offline_ollama)
    monkeypatch.setattr(worker_main, "_probe_qdrant", offline_qdrant)
    with TestClient(worker_main.app) as test_client:
        yield test_client, calls


def _post(client, **overrides):
    payload = {
        "case_id": 1,
        "question": "firewall 203.0.113.77 dport 8443",
        "context_artifacts": [_artifact()],
        "require_case_evidence": True,
    }
    payload.update(overrides)
    return client.post("/generate", json=payload, headers=HEADER)


def _ensure_auth(client, **overrides):
    """The token dependency still guards the new request fields."""
    payload = {"case_id": 1, "question": "synthetic", "require_case_evidence": True}
    payload.update(overrides)
    assert client.post("/generate", json=payload).status_code == 401
    assert client.post(
        "/generate", json=payload,
        headers={worker_main.WORKER_TOKEN_HEADER: "wrong-token"},
    ).status_code == 401


def test_health_budget_is_opt_in_and_matches_worker_arithmetic(harness):
    client, _ = harness
    ordinary = client.get("/health").json()
    # The routine health poll keeps its original shape; adding fields to it
    # would break the existing P01-01 health contract.
    assert set(ordinary) == {
        "status", "pytsk3", "pyewf", "ollama", "qdrant", "embeddings",
    }

    budget = client.get("/health?include_budget=1").json()["context_budget"]
    expected = worker_main.advertised_context_budget()
    assert budget == expected
    assert budget["num_ctx"] == worker_main.MAX_CONTEXT_TOKENS
    assert budget["num_predict"] == worker_main.MAX_OUTPUT_TOKENS
    assert budget["evidence_tokens"] == max(
        worker_main.MIN_EVIDENCE_TOKENS,
        worker_main.MAX_CONTEXT_TOKENS
        - worker_main.MAX_OUTPUT_TOKENS
        - worker_main.PROMPT_OVERHEAD_TOKENS,
    )
    assert budget["evidence_chars"] == int(
        budget["evidence_tokens"] * worker_main.CHARS_PER_TOKEN
    )
    assert budget["chars_per_artifact"] == (
        budget["evidence_chars"] // worker_main.MAX_CONTEXT_ARTIFACTS
    )
    assert budget["min_context_tokens"] == worker_main.MIN_CONTEXT_TOKENS


def test_budget_is_consistent_across_evidence_modes(harness):
    client, calls = harness
    responses = {}
    for mode in ("analysis", "summary", "timeline"):
        result = _post(client, mode=mode)
        assert result.status_code == 200
        responses[mode] = result.json()
        assert responses[mode]["success"] is True
        assert responses[mode]["context_budget"] == worker_main.resolve_context_budget(
            8192, 2048
        )
    reference = responses["analysis"]
    for mode in ("summary", "timeline"):
        assert responses[mode]["citations"] == reference["citations"]
        assert responses[mode]["context_warning"] == reference["context_warning"]
        assert responses[mode]["context_truncated"] == reference["context_truncated"]

    # Prompt-only modes carry no artifacts and therefore no citations.
    for mode in ("raw", "conversation"):
        calls["local"].clear()
        result = _post(client, mode=mode)
        assert result.status_code == 200
        assert result.json()["success"] is True
        assert result.json()["citations"] == []
        assert len(calls["local"]) == 1
        assert "firewall entry 203.0.113.77" not in calls["local"][0]["prompt"]


def test_full_capacity_context_is_clipped_not_rejected(harness):
    client, calls = harness
    artifacts = [
        _artifact(index, text=f"firewall entry {('x' * 20000)}")
        for index in range(1, 21)
    ]
    result = _post(client, context_artifacts=artifacts)
    assert result.status_code == 200
    body = result.json()
    assert body["success"] is True, body
    assert body["error"] is None
    assert body["context_truncated"] is True
    assert "shared" in body["context_warning"]
    assert "clipped" in body["context_warning"]
    assert "material context may be missing" in body["context_warning"]
    assert len(body["citations"]) == 20  # no source silently dropped
    assert [item["source_number"] for item in body["citations"]] == list(range(1, 21))
    assert len(calls["local"]) == 1
    budget = worker_main.resolve_context_budget(8192, 2048)
    included = sum(
        item["passage_end"] - item["passage_start"]
        for item in body["citations"]
    )
    assert 0 < included <= budget["evidence_chars"]
    prompt = calls["local"][0]["prompt"]
    assert "Context limitations:" in prompt
    assert body["context_warning"] in prompt
    assert "If no supplied passage" in prompt


def test_clipping_preserves_passage_offsets_and_citations(harness):
    client, calls = harness
    text = "firewall " + ("y" * 5000)
    result = _post(
        client,
        context_window_tokens=2048,
        max_tokens=512,
        context_artifacts=[_artifact(text=text, passage_start=500, passage_end=500 + len(text))],
    )
    assert result.status_code == 200
    body = result.json()
    assert body["success"] is True
    assert body["context_truncated"] is True
    citation = body["citations"][0]
    assert citation["passage_start"] == 500
    clipped_chars = citation["passage_end"] - 500
    assert 0 < clipped_chars < len(text)
    prompt = calls["local"][0]["prompt"]
    assert f"Passage characters: 500-{citation['passage_end']}" in prompt
    assert "Content:" in prompt


def test_explicitly_supplied_but_unusable_artifact_is_refused(harness):
    client, calls = harness
    for artifacts in (
        [_artifact(text="   \n\t")],
        [{"content_text": "firewall text without case identity"}],
        [{"artifact_id": "ART-0001-0001", "name": "only-metadata"}],
    ):
        result = _post(client, context_artifacts=artifacts)
        assert result.status_code == 200
        body = result.json()
        assert body["success"] is False
        assert body["reason_code"] == "insufficient_evidence"
        assert body["error"]
        assert "not evidence that" in body["error"]
        assert body["citations"] == []
    assert calls["local"] == []
    assert calls["cloud"] == []

    # A malformed element is rejected by request validation before generation.
    assert _post(client, context_artifacts=["not a dict"]).status_code == 422
    assert calls["local"] == []
    assert calls["cloud"] == []


def test_specific_artifact_reference_without_supplied_evidence_is_refused(harness):
    client, calls = harness
    result = _post(
        client,
        question="What does ART-0001-9999 contain about the firewall?",
        context_artifacts=[_artifact()],
    )
    body = result.json()
    assert result.status_code == 200
    assert body["success"] is False
    assert body["reason_code"] == "insufficient_evidence"
    assert "ART-0001-9999" in body["error"]
    assert calls["local"] == []


def test_retrieval_failure_is_distinct_from_insufficient_evidence(harness):
    client, calls = harness
    for status in ("failed", "UNKNOWN-VALUE"):
        result = _post(client, retrieval_status=status)
        body = result.json()
        assert result.status_code == 200
        assert body["success"] is False
        assert body["reason_code"] == "retrieval_failure"
        assert "search failure" in body["error"].lower()
        assert "not a finding" in body["error"]

    result = _post(client, retrieval_status="no_hits", context_artifacts=[])
    body = result.json()
    assert result.status_code == 200
    assert body["success"] is False
    assert body["reason_code"] == "insufficient_evidence"
    assert calls["local"] == []
    assert calls["cloud"] == []


def test_missing_relevance_signal_is_explicit_uncertainty_not_a_fabricated_gate(harness):
    """A saved unanswerable question with usable but unrelated passages.

    The eval kit records that unanswerable queries still overlap case text, so
    lexical overlap cannot honestly prove an answer exists. The worker must
    surface the uncertainty explicitly and instruct abstention without
    inventing facts of its own.
    """
    client, calls = harness
    result = _post(
        client,
        question="What is the capital of Finland?",
        context_artifacts=[_artifact(text="firewall log 203.0.113.77 dport=8443")],
    )
    body = result.json()
    assert result.status_code == 200
    assert body["success"] is True
    assert body["context_warning"]
    assert "No distinctive question term" in body["context_warning"]
    prompt = calls["local"][0]["prompt"]
    assert body["context_warning"] in prompt
    assert "evidence is insufficient" in prompt
    assert body["answer"] == "synthetic answer"  # worker adds no facts of its own


def test_saved_unanswerable_questions_are_refused_without_usable_evidence(harness):
    client, calls = harness
    queries = json.loads(
        (REPO_ROOT / "eval_kit" / "queries.json").read_text(encoding="utf-8")
    )
    unanswerable = queries["unanswerable"]
    assert len(unanswerable) == 8
    for case in unanswerable:
        result = _post(client, question=case["query"], context_artifacts=[])
        body = result.json()
        assert result.status_code == 200, case
        assert body["success"] is False, case
        assert body["reason_code"] == "insufficient_evidence", case
        assert body["answer"] == "", case
        assert body["citations"] == [], case
    assert calls["local"] == []
    assert calls["cloud"] == []


def test_provider_failure_reason_is_not_confused_with_evidence_failure(harness, monkeypatch):
    client, calls = harness

    async def broken(*_args, **_kwargs):
        raise worker_main.OllamaError("synthetic provider failure")

    monkeypatch.setattr(worker_main, "call_ollama", broken)
    result = _post(client)
    body = result.json()
    assert result.status_code == 200
    assert body["success"] is False
    assert body["reason_code"] == "provider_error"
    assert "provider failure" in body["error"]


def test_token_still_required_for_the_new_gate(harness):
    client, _ = harness
    _ensure_auth(client, context_artifacts=[_artifact()])


def test_no_client_supplied_secret_field_can_disable_the_gate(harness):
    client, calls = harness
    result = client.post(
        "/generate",
        json={
            "case_id": 1, "question": "synthetic", "require_case_evidence": True,
            "context_artifacts": [], "consent": True,
        },
        headers=HEADER,
    )
    assert result.status_code == 400
    assert result.json()["detail"] == worker_main._CLIENT_SECRET_DENIAL
    assert calls["local"] == []
    assert calls["cloud"] == []
