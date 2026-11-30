# IDFA Architecture

## Final-sprint additions (2026-11-30)

- **Investigation agent**: `app/ai/investigation_agent.py` exposes a read-only
  tool catalogue, a worker-backed model planner (`worker_tool_planner`) and a
  deterministic fallback. Artifact results are returned to `AskWorker`; other
  tool results are aggregated into `context_notes` for the prompt. The model
  has no SQL/shell/filesystem capability.
- **Graph support**: `RelationshipSupport` is the authoritative source for
  neighbourhood lookup, artifact-deletion cleanup and active-link filtering.
  Legacy JSON fields remain synchronized only for existing consumers.
- **Cloud dispatch**: per-connection pacing in `cloud_scheduler.py`,
  cross-process slot reservations in `provider_budget.py`, in-flight task
  cancellation in `cloud_queue.py`, TTL-based cache cleanup in
  `AnalysisService._purge_expired_cloud_cache`, and a fail-closed consent gate
  for cloud embeddings.
- **Geo Map**: `app/analysis/geo.py` + `_GeoMapCanvas` handle EXIF GPS, text
  coordinates and approximate IP regions; map imagery is supplied locally via
  `analysis.offline_map_dir`. No network map API is used.

## Original architecture

## 1. Actual current architecture

IDFA is a **two-process Windows desktop application**. The GUI is a PySide6
process; the forensic worker is a FastAPI process on `127.0.0.1:8000`. Both
run natively on Windows. Ollama (`11434`) and Qdrant (`6333`) are external
local services reached over HTTP.

- **GUI process** (`app/`): Qt widgets, SQLAlchemy/SQLite, auth/RBAC, case and
  evidence services, search UI, reports, settings. Never touches disk images
  directly; delegates examination to the worker.
- **Worker process** (`worker/main.py`): FastAPI, pytsk3/pyewf for image
  parsing, SHA-256 streaming, text extraction, AI generation and embedding
  endpoints. Guarded by HMAC request authentication (`_AUTH`, `_GENERATE_AUTH`)
  and registered-evidence path authorization.
- **Storage**: one SQLite database per data directory (`<data_dir>/idfa.db`),
  Alembic migrations, FTS5 virtual table `artifacts_fts`. Qdrant holds per-chunk
  vectors. Evidence files live under `<data_dir>/evidence/...`.

### Component responsibilities

| Component | Responsibility |
|---|---|
| `app/auth` | Users, roles, JWT, first-run admin, case access (`require_case_access`) |
| `app/cases` | Case lifecycle, archive, context |
| `app/evidence` | Registration, hashing, removal tombstone, permanent delete, custody |
| `app/examination` | Job queue, profiles, worker client, progress/cancel |
| `app/artifacts` | Artifact persistence, FTS5 search, semantic (Qdrant) search, RRF, citations |
| `app/analysis` | Background entity/relationship/timeline queue, cloud passage analysis, cross-source lead review |
| `app/ai` | Embeddings, chat service, case memory, RAG context (`prepare_evidence`) |
| `app/findings` | Draft/confirmed/rejected findings, AI citations, artifact links |
| `app/reports` | PDF report generation |
| `app/audit` | Custody events, audit trail |
| `app/ui` | PySide6 pages, navigation controller, thread registry |
| `worker` | Forensic examination, AI generation, embeddings, cloud-passage endpoint |

### Evidence processing flow

```
Register evidence (source path / stored copy)
  -> SHA-256 reference + computed hashes (app/evidence)
  -> ExaminationJob created (app/examination)
  -> Worker /examine (partition -> filesystem -> file traversal -> artifact extraction)
  -> Artifacts persisted (app/artifacts) with source_path/offset
  -> AnalysisJob enqueued per examination (app/analysis/service)
  -> Runner (QTimer + thread) runs entity/relationship/timeline extraction
  -> Optional cloud passage analysis (separate AnalysisJob, cloud_examination_job_id)
  -> Optional cross-source lead review (one anchor at a time, paced)
```

### AI processing flow

- **Offline**: Ollama phi3:mini (chat) + all-minilm (embeddings). Qdrant vectors.
- **Cloud**: OpenAI-compatible endpoint (e.g. NVIDIA NIM) for chat and/or
  embeddings, gated by per-case consent (`Case.cloud_ai_consent_at`,
  `cloud_evidence_scope` = SHA-256 of `[connection_id, endpoint, model]`).
- **Chat**: `/generate/case-chat` (named connection) with `prepare_evidence`
  (`focus_ranked` allocation). Context + citations + refusal on insufficient evidence.
- **Cloud evidence analysis**: `/analysis/cloud-passage`, one passage at a time,
  bounded queue, persisted progress, resume without losing completed work.

### Database relationships (high level)

- `cases` 1—N `evidence`, `examination_jobs`, `analysis_jobs`, `artifacts`,
  `entities`, `findings`, `ai_chat_messages`, `custody_events`.
- `artifacts` N—1 `evidence`, `examination_jobs`; 1—N `entities`, `events`.
- `analysis_jobs` 1—N `cloud_analysis_passages`.
- `findings` M—N `artifacts` (via `finding_artifact_links`), citations stored
  as JSON with passage ids/offsets/provider/model.
- Migrations 001–009 in `migrations/versions/`.

### Worker communication

GUI -> worker over HTTP/JSON (httpx). Paths are passed through unchanged
(both run on Windows). Long operations run on background threads; UI updates
via Qt signals. Worker identity verified by HMAC nonce before use.

### Case isolation

Every service query scopes by `case_id`. `require_case_access(user, case_id,
write=...)` guards writes. Worker endpoints require a token and registered-path
authorization; arbitrary paths return 403.

### Offline and cloud execution paths

- `ollama.provider` / `embeddings.provider` each `ollama` or `openai`.
- `embeddings.provider == "disabled"` ("Disabled / later") runs Ollama-free:
  semantic indexing shows pending; chat falls back to keyword retrieval.
- Ollama lifecycle (`app/util/ollama_service.py`) launches only when a provider
  is local; stops only an IDFA-launched instance (PID verified by image name).

### Persistent memory architecture

- Case-scoped `AIChatMessage` rows (role, mode, content, citations JSON).
- Investigator questions only are fed back as follow-up context (never prior
  AI answers). `case_memory` mode stores explicit "Remember:" notes, recalled
  on demand, never sent to cloud providers.
- Findings store AI citations and artifact links; confirmed/rejected state
  persists across re-analysis.

### Incremental correlation architecture

- `app/analysis/relationships.py` rebuilds the graph per run: `shared_entity`,
  `related_artifacts`, `duplicate_content`. Confirmed/rejected rows survive;
  unreviewed rows recomputed. Hubs (> `hub_fraction`) skipped; paths/timestamps
  never link artifacts.
- Cross-source lead review compares completed cloud passages one anchor at a
  time, paced, creating unverified draft findings with literal excerpts.

## 2. Proposed final architecture (target)

Keep the two-process design and the existing data model. Consolidate toward:

1. A single provider-independent AI service used by chat, analysis, and cloud
   analysis (no silent fallback to local inference when cloud is selected).
2. Incremental, resumable indexing (embeddings, entities, graph) keyed by
   content hash, so unchanged artifacts are never reprocessed.
3. Direct factual answers from SQLite/FTS for simple questions before any LLM.
4. Bounded multi-step reasoning with citation validation and
   insufficient-evidence handling.
5. Interactive knowledge graph (NetworkX layout + PySide6 view) and timeline.
6. Offline Geo Map with verified local assets only.
7. Tamper-evident audit (hash-chained custody events) and report integrity.

## 3. Mermaid: high-level

```mermaid
flowchart LR
  GUI[PySide6 GUI] -->|HTTP+HMAC| W[FastAPI worker]
  GUI --> DB[(SQLite + FTS5)]
  W --> IMG[pytsk3/pyewf]
  W --> OLL[Ollama]
  W --> QD[Qdrant]
  GUI --> QD
  GUI --> AI[AI service]
  AI --> OLL
  AI --> CLOUD[Cloud API]
```
