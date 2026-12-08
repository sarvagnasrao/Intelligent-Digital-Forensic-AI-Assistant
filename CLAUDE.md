# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

Intelligent Digital Forensic AI Assistant (IDFA): an offline, air-gap-friendly
forensics workstation. Investigators upload evidence (disk images, documents,
email, media, registry hives), the backend extracts text and metadata, indexes it
into a per-case Qdrant vector store, and answers questions through a local Ollama
LLM with a RAG pipeline. No evidence ever leaves the machine.

- **Backend:** Python 3.12, FastAPI + uvicorn, SQLAlchemy on SQLite
  (`data/forensic.db`), embedded Qdrant, spaCy NER, NetworkX graphs.
  Entry point `backend.main:app`, port **8000**.
- **Frontend:** React 18 + Vite 5 + Tailwind, port **3000** (falls back to 5173
  if busy). npm only; `frontend/package-lock.json` is the lockfile of record.
- **LLM:** Ollama on port **11434**, default model `llama3.2:3b` (`OLLAMA_MODEL`).
- **Embeddings:** local `sentence-transformers/all-MiniLM-L6-v2` (384-dim),
  *not* Ollama. `get_ollama_embeddings` is a misnomer.

## Read first

- `SETUP.md` – one-page install and troubleshooting.
- `AGENTS.md` – current handoffs from previous agent sessions.
- `PROGRESS.md` – continuation ledger for the backend-hardening job (done / to do,
  hard rules, exact commands). `AUDIT_BASELINE.md` has findings with `file:line`.
- `tests/README.md` – what each verification script proves and how to run it.
- `SETUP_NOTES.md` – facts for the maintainer's Windows dev box only.

## Layout

```
backend/
  main.py            FastAPI app, lifespan, websockets (/ws/global, /ws/cases/{id}),
                     misc /api endpoints (status, search, dashboard, activity)
  routers/           one router per area: auth, cases, evidence, queries, entities,
                     notes, audit, queue, reports, watchlist, credentials,
                     case_access, storage
  modules/           domain logic: ingestion (forensic_ingestion, text_parser,
                     media_extractor, registry_parser), vector_store, rag_engine,
                     lexical (BM25), graph_builder, ollama_client, job_worker,
                     resource_governor, service_health, index_provenance, ...
  ingestion.py       job pipeline (run_ingestion_with_progress)
  models.py, schemas.py, database.py, auth.py, dependencies.py (settings)
  migrate_*.py       hand-written SQLite migrations, run in order by migrate_all.py
frontend/src/
  pages/             one component per screen; routes in App.jsx
  components/, hooks/, context/ (Auth, Theme), api/client.js (all HTTP calls)
tests/               verify_*.py executable checks + run_gate.py (not pytest)
reports/             per-workstream agent logs
```

## Commands

Run everything from the repo root. Backend commands need `PYTHONPATH=.`.
On Windows use `venv\Scripts\python.exe` and `$env:PYTHONPATH="."`.

```bash
./setup.sh                                   # first-time install (venv, deps, spaCy models, migrations, npm)
./start.sh                                   # start Ollama + backend + frontend

PYTHONPATH=. venv/bin/python -m uvicorn backend.main:app --reload --port 8000
cd frontend && npm run dev                   # Vite dev server on :3000
cd frontend && npm run build                 # production build; use as the frontend check

PYTHONPATH=. venv/bin/python backend/migrate_all.py    # idempotent, safe to re-run
PYTHONPATH=. venv/bin/python backend/seed_demo.py      # demo cases and users
```

Health: `http://localhost:8000/api/status`, API docs: `http://localhost:8000/docs`.

## Tests

There is no pytest suite. Each `tests/verify_*.py` is a standalone script that
runs the real code and prints `PASS`/`FAIL` lines plus a summary.

```bash
PYTHONPATH=. venv/bin/python tests/verify_<area>.py    # one suite (preferred while iterating)
PYTHONPATH=. venv/bin/python tests/run_gate.py         # all registered suites, totalled
```

- **Read the totals, not the exit code.** `run_gate.py` refuses to total if any
  suite's summary is unreadable.
- **Stop the backend before running the self-contained suites.** A live server
  shares `data/forensic.db` and its worker picks up `Queued` jobs, racing the
  tests for the per-case Qdrant directory.
- `verify_live_stack.py` needs Ollama, backend and frontend running; it is
  excluded from the gate.
- `verify_provenance_discriminating.py` deliberately reverts `vector_store.py`.
  Never run it alongside anything else.
- A new suite must be registered in `SUITES` (or `EXCLUDED`, with a reason) in
  `tests/run_gate.py`.
- Write the suite first and run it against the unmodified tree to record the real
  failure, then fix, then re-run. A test that cannot go red proves nothing.

## Rules that matter here

1. **`None` means "not measured", never `0`.** An unmeasurable metric returns
   `None` plus a reason. Never coerce it to `0`, `False`, `[]` or `"ok"`; that
   fabricated value is the bug class most of the test suite exists to prevent.
2. **A failure is never reported as success.** A failed search must raise, not
   return `[]` (an empty result reads as exculpatory). A failed index ends the job
   `Failed`, not `Completed - 0 chunks`.
3. **Honesty over green.** Never weaken an assertion, skip or disable a test, or
   claim a command passed without seeing its output.
4. **Import safety.** `vector_store` imports torch / sentence-transformers lazily.
   Do not import the embedding stack at module import time; `backend.main` must
   import without it. On Windows, importing scikit-learn before torch breaks torch.
5. **Two homes for indexes.** A case's Qdrant index may live at
   `case_qdrant_path()` or the relocated `resolve_qdrant_dir()` path. Check both.
6. **Access scoping is load-bearing.** Case endpoints go through
   `check_case_access`; non-Admin users see only cases they have a `CaseAccess`
   row for. Identity fields (author, investigator) come from the authenticated
   user, never the request body.
7. **Chain of custody.** Never commit evidence or case data (`data/`, disk images,
   `vendor/`, `.env`); `.gitignore` covers them. Deleting a case via the API is a
   soft delete by design.
8. **Schema changes** need a new `backend/migrate_<name>.py` registered at the end
   of the list in `backend/migrate_all.py`, written to be safe to re-run.
9. **Frontend HTTP calls** belong in `frontend/src/api/client.js`; new screens
   need a route in `App.jsx` and usually a `Sidebar.jsx` entry.
