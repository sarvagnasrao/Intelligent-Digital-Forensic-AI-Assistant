---
name: IDFA search and grounding
description: Use for FTS5, Qdrant, embeddings, hybrid RRF retrieval, Ollama, citations or AI answers in IDFA. Follows one known query from source occurrence to ranked result to displayed citation and distinguishes retrieval failure, zero matches and unsupported answers.
---

## Procedure
1. Follow one known query end to end: source occurrence -> index row -> retrieval rank -> UI citation.
2. Check case scoping and context budget before inspecting the model prompt; embeddings must match the configured model.
3. For AI changes use a known-answer synthetic fixture AND an unanswerable question; require explicit insufficient-evidence answers.
4. When a citation is wrong, find the exact step where source identity is lost; do not change thresholds to make results look better.
5. Treat an inferred relationship as a navigation hint, not an observed fact.

## Entry points
`app/artifacts/service.py` (`hybrid_search`, `index_artifacts`), `app/ai/embeddings.py`, `app/ai/`, `app/ui/pages/ai_analysis_page.py`, `app/ui/pages/artifacts_search_page.py`, `eval_kit/`, `docs/verification/P01-07.md`.

## Cheapest verification
```powershell
$env:QT_QPA_PLATFORM='offscreen'
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m pytest -p no:cacheprovider -q tests/test_search.py tests/test_rag_retrieval.py tests/test_ai_citation_offsets_isolated.py
```

## Stay unloaded when
The problem is evidence integrity on disk — use `idfa-forensic-integrity`.
