# IDFA — Source and Test Index

Reconciled 2026-11-27 for `improvement/gui-polish` @ `9ff5fb9f5123fa77fce7980684097f90c2db75ae`. Update only the entries changed by a task; this is a navigation aid, not a second roadmap.

## Final-sprint source map (2026-11-30)

| Module | Role |
|---|---|
| `app/ai/investigation_agent.py` | Read-only tool registry, model planner, bounded fallback plan |
| `app/ui/pages/ai_analysis_page.py` | Agent invocation and context-note aggregation |
| `worker/main.py` | Generation endpoint, citation and claim-support warnings |
| `app/analysis/relationships.py` | Incremental graph and normalized support reconciliation |
| `app/analysis/contradiction_service.py` | Bounded, non-destructive contradiction candidates |
| `app/analysis/case_memory_correlation.py` | Alias normalization, correlation, reconsideration |
| `app/analysis/lead_service.py` | Content-based lead identity and FindingService review |
| `app/analysis/cloud_queue.py` | Concurrent cloud dispatch, cancellation, cache writes |
| `app/analysis/cloud_scheduler.py` | Per-provider pacing and capped backoff |
| `app/analysis/provider_budget.py` | Cross-process reservations and lease renewal |
| `app/ai/embeddings.py` | Consent-gated cloud embeddings and persistent cache |
| `app/analysis/geo.py` | EXIF/IP/text coordinate helpers |
| `app/ui/pages/entities_timeline_page.py` | Geo Map, graph, timeline tabs |
| `app/ui/pages/investigation_tools_page.py` | Memory, leads, watchlists, bundles |
| `app/cases/bundle_service.py` | Versioned case bundle export/import |
| `app/ui/pages/audit_page.py`, `global_audit_page.py` | Hash-chain verification controls |
| `app/ui/pages/reports_page.py` | Report hash verification control |
| `migrations/versions/019..024` | Outstanding revisions (not executed) |
| `docs/MIGRATION_INVENTORY.md` | Consolidated 001–024 revision, cleanup and downgrade inventory |

## Runtime entry points

| Path | Role | Key interfaces | Tests |
|---|---|---|---|
| `app/__main__.py` | GUI entry, first-run admin, startup recovery, shutdown exit | `create_default_user`, `recover_interrupted_jobs`, `_leave_if_threads_are_still_running` | `tests/test_firstrun.py`, `tests/test_db_schema.py` |
| `worker/main.py` | FastAPI forensic/AI worker | `/examine`, `/examine/{job_id}/{progress,pause,resume,cancel}`, `/extract-artifact`, `/generate`, `/generate/case-chat`, `/embed`, `/search` | `tests/test_worker_api.py`, `tests/test_worker_examination_serialization.py`, `tests/test_worker_cloud_consent_isolated.py` |
| `app/ui/pages/settings_page.py`, `app/ui/pages/ai_analysis_page.py`, `app/config.py` | Saved case-chat selection and case cloud consent | `SettingsPage._refresh_case_ai`, `AIAnalysisPage._refresh_models`, `AskWorker._generate`, `OllamaConfig.case_chat_connection_id` | `tests/test_configured_chat_models_isolated.py`, `tests/test_ai_connection_routing_unit.py` |
| `scripts/setup.ps1`, `scripts/start_idfa.ps1`, `scripts/stop_idfa.ps1`, `scripts/uninstall.ps1` | Windows lifecycle and packaging | `Initialize-Database`, `Start-*`, `Test-SafeDataPath` | manual/clean-machine gates (P11) |
| `scripts/verify_environment.py` | Isolated runtime and test-collection probe (P00-02) | `build_isolated_env`, module probes, `pytest --collect-only` using `sys.executable` | `docs/verification/P00-02.md` |
| `.opencode/plugins/idfa-router/` | Per-prompt automatic routing discovered by OpenCode 2.4.2 | `index.js` (hook), `routing.js` (pure rules), `package.json` | `scripts/idfa_route_test.mjs`, `docs/verification/OPENCODE_WORKFLOW.md` |
| `worker/main.py` | Native image readers and partition/filesystem traversal | widened `.NNN`/`.E99` suffix gate; explicit EWF-unavailable error | `tests/test_worker_image_readers_matrix.py` |
| `forensic_case_kit/evidence/DISK-03_SplitRaw/AURORA-SPLIT.001–.003` | Synthetic segmented RAW fixture with manifest | byte-accurate split-set and boundary tests | `tests/test_worker_image_readers_matrix.py` |
| `scripts/idfa_route_check.ps1`, `scripts/idfa_route_test.mjs`, `scripts/graphify_update.ps1` | Routing diagnostic, deterministic rule check, lead-owned graph update | no application dependency | `docs/OPENCODE_WORKFLOW.md` |

## Application layers

| Path | Responsibility | Notes |
|---|---|---|
| `app/ui/` | PySide6 shells, pages, dialogs, theme, quick switcher, thread registry | 21 routes; `qt_threads.py` has a `request_stop()` hook; artifact deletion and diagnostics lifecycle repaired in P10-01 |
| `app/auth/` | Users, roles, PBKDF2, case access, token code | process-local sign-in lockout (P01-08); token subsystem unused by GUI |
| `app/cases/` | Case CRUD, archive/restore, overview/statistics | actor checks incomplete in some reads/updates |
| `app/evidence/` | Intake, hashing, verification, removal, export, custody | independent source/destination hashes (P01-04); safeguarded bulk intake with `plan_intake`/`bulk_register`/`file_health` (P02-02) |
| `app/examination/` | Jobs, progress, cancellation, artifact persistence | durable jobs with interruption recovery |
| `app/artifacts/` | FTS5/regex/semantic/hybrid search, indexing, entities | `app/artifacts/service.py` central |
| `app/analysis/` | Deterministic extractors, model NER, relationships, timeline, queue | SQLite relationship store retained |
| `app/findings/` | Findings, artifact links, identity hypotheses, review | status history absent |
| `app/reports/` | Templates, ReportLab generation, provenance | audit/guard gaps |
| `app/audit/` | Audit events and custody records | many helper events unwired |
| `app/ai/` | Chat persistence, embeddings, case briefing | cloud consent partly enforced |
| `app/db/`, `migrations/` | SQLAlchemy models, sessions, Alembic revisions | two schema authorities (technical debt) |
| `app/util/worker_auth.py` | Per-launch worker credential (P01-01) | `issue_token`, `worker_headers`, `verify_owned_worker` |
| `app/util/`, `inference_device.py` | DPAPI, process/service probes, device policy | `inference_device.py` untracked at reconciliation |

## Verification evidence

| Path | Purpose |
|---|---|
| `docs/PROJECT_IMPLEMENTATION_AUDIT.md` | immutable baseline audit |
| `docs/PROJECT_COMPLETION_BACKLOG.md` | original repair IDs and acceptance criteria |
| `docs/MASTER_IMPLEMENTATION_PLAN.md` | canonical phase/task register |
| `PROJECT_STATE.yaml` | live ledger |
| `docs/verification/<TASK-ID>.md` | per-task commands, results and limitations |
| `docs/OPENCODE_WORKFLOW.md`, `docs/verification/OPENCODE_WORKFLOW.md` | project-local automatic routing contract and observed evidence |
| `docs/DECISIONS.md` | append-only scope/architecture decisions |
| `eval_kit/` | synthetic retrieval/AI harness and saved raw results |
| `forensic_case_kit/` | synthetic Silverline case fixtures and builders |
| `paper_snapshots/` | captured GUI screenshots (historical report evidence) |

## Known stale/dead paths

- `backend/` and `frontend/` contain only compiled/build debris from the retired web application; not active.
- A second `venv/` exists beside `.venv`; dependency sets differ.
- `docs/PROJECT_COMPLETION_PLAN.md` and `docs/GUI_VISUAL_QA.md` describe related branches and remain useful historical guidance, not current status.
