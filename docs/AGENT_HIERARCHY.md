# IDFA 15-agent engineering hierarchy (master checkpoint)

Baseline: `224962bdeb49048183cfdc754e4ba63bc898a1b3` (release/idfa-desktop).

## Master — Agent 00
Owns final architecture, integration, security, migrations, configuration,
documentation, Git publication and final report.

## Submaster A — Agent 01 (forensic data pipeline)
Supervises Workers 01–03. Owns `app/processing/service.py` for pipeline integration.

## Submaster B — Agent 02 (AI and retrieval engine)
Supervises Workers 04–07. Owns `app/analysis/service.py` for domain integration.

## Submaster C — Agent 03 (investigation intelligence and product)
Supervises Workers 08–11. Owns `app/audit/service.py` and
`app/cases/bundle_service.py` for accountability integration.

## Workers and exclusive ownership
- Worker 01 — evidence intake/disk readers: `app/evidence/*`
- Worker 02 — examination orchestration: `app/examination/*`
- Worker 03 — extended extraction: `worker/extended_extraction.py`,
  `worker/email_extraction.py`, `worker/mbox_extraction.py`,
  `worker/rtf_extraction.py`, `worker/vcard_extraction.py`,
  `worker/document_extraction.py`
- Worker 04 — search/vectorization: `app/artifacts/service.py`,
  `app/ai/embeddings.py`, `app/ai/embedding_cache.py`
- Worker 05 — cloud processing: `app/analysis/cloud_queue.py`,
  `app/analysis/cloud_scheduler.py`, `app/analysis/provider_budget.py`,
  `app/analysis/cloud_client.py`, `app/analysis/cloud_results.py`,
  `app/analysis/cloud_authorization.py`
- Worker 06 — AI engine/agent: `app/ai/investigation_agent.py`,
  `app/ai/chat_service.py`, `app/ai/direct_answers.py`, `app/ai/case_briefing.py`
- Worker 07 — progressive memory: `app/ai/case_memory.py`, memory-specific
  `app/ai/models.py`, `app/analysis/case_memory_correlation.py`
- Worker 08 — graph: `app/analysis/relationships.py`
- Worker 09 — advanced intelligence: `app/analysis/anomaly_service.py`,
  `contradiction_service.py`, `credential_service.py`, `watchlist_service.py`,
  `lead_service.py`
- Worker 10 — geo: `app/analysis/geo.py`
- Worker 11 — GUI/deployment: `app/ui/pages/*`, `app/ui/main_window.py`,
  `scripts/*`, `installer/*`

## Master-owned (workers may only propose changes)
`app/config.py`, `app/db/__init__.py`, cross-domain `app/analysis/models.py`,
`worker/main.py`, `PROJECT_STATE.yaml`, all `migrations/versions/*`, all `docs/*`,
shared security services.

## Shared contracts
- `authorize_destination(session, case_id, *, connection_id, endpoint, model, required=False)` — destination-scoped cloud consent.
- `with_lease(provider_key, action, *, max_wait=30)` — authoritative cross-process provider reservation (worker side only).
- `InvestigationAgent.collect_with_plan(question, planner=..., expand_graph=..., max_artifacts=...)` — bounded model-directed retrieval; `context_notes` and `executed_plan` expose results.
- `extract_identifiers(text)`, `normalize_identifier(value)`, `correlate_memory(...)`, `reconsider_leads_for_memory(...)`.
- `RelationshipBuilder.reconcile_support_incremental(ids)`, `populate_support_full()`.

## Absolute restrictions for every agent
NO tests of any kind; no app/worker launch; no migration execution; no benchmarks;
no live API probes; no packaging/installer build; no CI; no dependency/model/asset
downloads; no force-push; no history rewriting; no commits or pushes by workers.
`testing_authorized` stays false. Preserve evidence, databases, stashes, branches,
configuration and user data.

## Status
All 14 subordinate agents reported. Master reviewed each domain diff, resolved
cross-agent contracts, closed residual interface gaps and performed the static
integration audit. No tests, launches, migrations, builds or commits were run by
any agent. Publication is performed by the Master only.
