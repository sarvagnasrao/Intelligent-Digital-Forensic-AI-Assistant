# IDFA — Project Implementation and Functional Audit

**Audit date:** 27 November 2026
**Repository:** https://github.com/sarvagnasrao/Intelligent-Digital-Forensic-AI-Assistant
**Branch:** `improvement/gui-polish`
**HEAD:** `9ff5fb9f5123fa77fce7980684097f90c2db75ae`
**Previously inspected commit:** `9ff5fb9f5123fa77fce7980684097f90c2db75ae` (same commit)
**Scope:** independent verification only. No application code, production data, database schema, Git history or evidence was modified by the audit.

> This is a working audit file. Sections are being completed from source inspection, recorded test output and a live desktop workflow. Statements are separated into verified behaviour, implementation without verification, partial behaviour and missing functionality.

## 1. Executive summary

IDFA has a substantial, coherent desktop implementation: case and evidence management, integrity hashing, examination with progress/cancel/pause, artifact extraction, FTS5 + Qdrant hybrid retrieval, deterministic entity and relationship analysis, timeline, findings, templated PDF reports, audit/custody records and a local Ollama question-answering path. An isolated service-level workflow completed every stage from case creation through report generation and audit/custody recording, and those records persisted when read back in a fresh process.

The project is **not complete and not ready for professional forensic deployment**. Two unauthenticated-worker exposures are P0. An uncommitted GUI simplification hides cloud-consent and save-finding controls while their handlers still require them; the committed test suite has at least one regression against that working tree, and the full suite stalls after 17%. Evidence copy verification is incomplete, AI retrieval can exceed the worker's context budget, abstention is unreliable, and several original objectives (anomaly detection, credential scanning, watchlists, contradiction detection, geo intelligence, interactive graph, case import, OCR) are absent.

Completion percentages are deliberately not presented as overall correctness. See §15 for a requirement-count summary with an explicit denominator.

## 2. Baseline and repository state

### 2.1 Git state

`git rev-parse HEAD` returned `9ff5fb9f5123fa77fce7980684097f90c2db75ae` and `git branch --show-current` returned `improvement/gui-polish`. `git ls-remote --heads origin` reported the same SHA for `refs/heads/improvement/gui-polish`, so the selected branch is currently in sync with the remote. Other remote branches exist: `Desktop-Application` (`0cd0ddc`), `improvement/forensic-hardening-roadmap` (`a03a602`), `main` (`a86b2c7`) and `newww` (`c44c671`). They were not checked out or merged.

The working tree at audit start contained modified files: `app/ai/embeddings.py`, `app/config.py`, `app/findings/service.py`, `app/ui/pages/ai_analysis_page.py`, `app/ui/pages/findings_page.py`, `app/ui/pages/reports_page.py` and `worker/main.py`. Untracked additions included `PROJECT_DETAILS.md`, `eval_kit/`, `forensic_case_kit/`, `paper_snapshots/`, `inference_device.py`, `frontend/` and `venv/`. These are local working-tree changes, not part of the audited commit. Findings must distinguish committed code from these local modifications.

### 2.2 Documentation inspected

`AGENTS.md`, `README.md`, `DEVELOPER_SETUP.md`, `docs/PROJECT_COMPLETION_PLAN.md` and `docs/GUI_VISUAL_QA.md` were present. `PROJECT_STATE.yaml`, `IDFAA_Detailed_Project_Summary.pdf` and a dedicated recovery audit document were not found in this checkout. The completion plan is explicitly a roadmap and itself says its tasks are not claims of completed implementation. It names a different baseline and working branch, so it was used as a source of intended requirements, not as proof of current behaviour.

## 3. Actual architecture and technology stack

The selected desktop branch is a two-process Windows application. `app/ui/` contains PySide6 pages and services, `app/*/service.py` implements most business rules, `worker/main.py` is a loopback FastAPI worker for examination, extraction, embedding and generation, SQLite stores case/evidence/artifact/finding/report/audit records, Qdrant is a separate local vector service, and Ollama serves `phi3:mini` and `all-minilm`. Database access uses SQLAlchemy 2 and Alembic. PDFs use ReportLab. The repository also carries legacy `backend/`, `frontend/`, a second `venv/` and documentation from retired web/hardening branches; these are not the audited desktop implementation.

## 4. Complete feature-status matrix

### 4.1 Search, retrieval, AI and investigative intelligence (workstream complete)

| Feature | Status | Evidence and finding | Priority |
|---|---|---|---|
| Keyword FTS5 search | PARTIALLY WORKING | `app/artifacts/service.py:396-514` implements BM25, snippets, case scope and filters; `build_fts_query()` at `:177-194` misclassifies natural-language “and” as FTS syntax. Six syntax errors/three queries in saved eval; errors are surfaced, not silent. | P1 |
| Exact identifier, phrase, regex, metadata/date filters | VERIFIED WORKING | `keyword_search()` filters on artifact type/evidence/date; `regex_search()` at `:516-597` scans up to 5000 rows and reports invalid regex. Tests in `tests/test_search.py` and isolated filter tests. | P2 |
| Case scope / isolation | VERIFIED WORKING with caveat | SQL case predicates and Qdrant payload filter; cross-case probes returned 0 foreign chunks. Saved retrieval JSON also records `index_reports.B = {"indexed":0,"error":"Event loop is closed"}`, an inconsistency requiring rerun. | P2 |
| Semantic embeddings and indexing | VERIFIED WORKING (genuine model) | `app/ai/embeddings.py` calls Ollama `/api/embed`, 384 dims; deterministic UUID5 points, per-case collections, fail-closed index status. Real eval: 36/36 artifacts, 66 chunks, 0 failures, all-minilm. | P1 (settings drift) |
| Hybrid RRF fusion | VERIFIED WORKING | `app/artifacts/service.py:724-790`, RRF k=60, dedup by artifact. Measured R@20 30/30, MRR 0.7978, median 859.58 ms. | P1 (no relevance gate) |
| Retrieval error reporting | PARTIALLY WORKING | `semantic_search()` at `:715-719` swallows every exception and returns `[]`; outages look like empty results. | P1 |
| Worker `/search` endpoint | PARTIALLY WORKING | `worker/main.py:2037-2089` docstring claims hybrid RRF but implements semantic-only Qdrant, hard-codes collection prefix and has no auth. GUI does not use it. | P2 |
| Ollama local generation | VERIFIED WORKING | `worker/main.py:1632-1719`, real phi3:mini execution; context/output clamped by `resolve_generation_limits()` at `:1596-1620`. Saved eval median 26.13 s. | P2 (docs stale) |
| RAG context and citations | PARTIALLY WORKING | Source blocks and `[Source N]` validation exist, but no claim-support verification. Quick run: 4/6 answers had no source marker. Full run has `grounding:null`. | P1 |
| Insufficient-evidence gate | PARTIALLY WORKING | Only empty retrieval stops generation. No term-overlap or score floor; saved eval had 4/8 unanswerable queries reach the model. | P0 |
| Prompt-injection resistance | PARTIALLY WORKING | Prompt says evidence is untrusted; no structural delimiter/escaping. Literal-quote check is only in NER, not generated narratives. | P1 |
| Cancellation and errors | PARTIALLY WORKING | Stop button uses `threading.Event`, but the synchronous `httpx.Client.post()` cannot be aborted mid-flight. | P2 |
| Cloud consent | PARTIALLY WORKING | Case consent enforced in GUI retrieval/indexing paths, not in worker `/generate`; consent UI is hidden in the clean page. | P1 |
| Chat persistence | VERIFIED WORKING | `app/ai/chat_service.py` and `ai_chat_messages`, case scoped; tests exist. | P3 |
| Case briefing helper | IMPLEMENTED — UNVERIFIED | `app/ai/case_briefing.py` is deterministic and refuses unsupported claims; no dedicated test found. | P3 |
| Deterministic entity extraction | VERIFIED WORKING | `app/analysis/extractors.py`, validators, normalization, dedup and 200-per-artifact cap, extensive tests. | P3 |
| Model-assisted NER | IMPLEMENTED — UNVERIFIED | `app/analysis/llm.py` requires literal quotes; tests mock `_ask`; real-model precision/recall not measured. | P1 |
| Relationships and provenance | VERIFIED WORKING | `app/analysis/relationships.py` rebuilds reviewable SQLite links with literal excerpts; reviewed rows survive rebuild. | P2 |
| Interactive graph visualization | PARTIALLY WORKING | Tables with filters and review controls; no node-edge canvas or zoomable graph. | P2 |
| Re-index idempotency | VERIFIED WORKING | Deterministic point IDs, stale-point cleanup, fail-closed status, dedicated tests. | P2 |
| Timeline | VERIFIED WORKING | `app/analysis/service.py:489-537` records file MAC events; content timestamps not wired. | P2 |
| Anomaly detection | NOT IMPLEMENTED | No detector code; only synthetic dataset label and stale docs. | P2 |
| Shannon entropy | NOT IMPLEMENTED | Only a low-entropy placeholder-hash validator; no entropy feature. | P3 |
| Credential discovery | NOT IMPLEMENTED | No scanner; username/device-id regexes are not credential discovery. | P2 |
| Keyword watchlist | NOT IMPLEMENTED | No model, table, UI or matching logic. | P2 |
| Contradiction detection | NOT IMPLEMENTED | No detector; only prompt guidance and manual identity alternatives. | P2 |
| Geo / EXIF / IP geolocation | NOT IMPLEMENTED | No EXIF parser or map; IP addresses extracted but never geolocated. | P2 |
| Artifact comparison | PARTIALLY WORKING | Byte-equality duplicate-content edges only; no side-by-side diff. | P2 |
| AI context budget | BROKEN at full UI capacity | GUI can supply 20 artifacts × up to 20,000 characters, while worker rejects evidence above roughly 18,700 characters. | P0 |

Saved evaluation numbers must be quoted with caveats: retrieval used 6000/200 chunks rather than the 1200/200 default; six FTS syntax errors were retried with quoted queries; the full LLM JSON records one timed-out answer, which the kit's own rules call invalid; the full pipeline used direct Ollama rather than the worker prompt builder; claim judging sheets are empty, so no answer-faithfulness rate exists.

## 5. Original requirements traceability matrix (FR-01–FR-22)

The numbering below follows the audit brief, not `Original Report.docx` (which defines a different FR-1…FR-24 set for the retired web application).

| FR | Requirement | Status | Key evidence / gap |
|---|---|---|---|
| FR-01 | User registration/authentication | IMPLEMENTED — UNVERIFIED | PBKDF2 600k, first-run admin, login UI; no self-registration, TOTP, lockout or rate limiting |
| FR-02 | Role-based user management | VERIFIED WORKING (narrow) | Three roles; service case-write checks and one executed authorization test; admin guards are GUI-only |
| FR-03 | Case management | IMPLEMENTED — UNVERIFIED | CRUD/archive/restore/stats; update_case has no actor check; only targeted tests executed |
| FR-04 | Multiple evidence uploads | IMPLEMENTED — UNVERIFIED | Single-file registration verified; bulk/folder intake deliberately blocked |
| FR-05 | Integrity verification | VERIFIED WORKING (narrow) | SHA-256/MD5 and wrong-reference test executed; no independent source/destination check |
| FR-06 | Automated text/metadata extraction | IMPLEMENTED — UNVERIFIED | Many real format extractors and tests; no OCR/Whisper/registry/EXIF structured interpretation |
| FR-07 | Indexing/retrieval | VERIFIED WORKING (narrow) | FTS5 + Qdrant RRF; case-scope and syntax tests executed; FTS passthrough bug remains |
| FR-08 | Natural-language AI investigation | PARTIALLY WORKING | Real Ollama path; exact-ID tests executed; no relevance gate, no claim-level grounding |
| FR-09 | Citations/query history | IMPLEMENTED — UNVERIFIED | `[Source n]` blocks, per-case chat; 4/6 quick answers had empty sources |
| FR-10 | Automated entity identification | IMPLEMENTED — UNVERIFIED | Deterministic extractors well tested; model NER precision unmeasured |
| FR-11 | Entity relationship visualization | IMPLEMENTED — UNVERIFIED | Relationship table with provenance/review; no interactive graph |
| FR-12 | Timeline reconstruction | IMPLEMENTED — UNVERIFIED | File MAC events; content timestamps not wired; no comparison view |
| FR-13 | Anomaly detection | NOT IMPLEMENTED | No detector code |
| FR-14 | Credential discovery/review | NOT IMPLEMENTED | No credential scanner |
| FR-15 | Keyword watchlist | NOT IMPLEMENTED | No model/table/UI |
| FR-16 | Investigation notes | PARTIALLY WORKING | Notes exist as finding/artifact metadata only; no standalone notes page |
| FR-17 | Contradiction detection | PARTIALLY WORKING | Manual `supports/contradicts` relevance labels only; no automated detector |
| FR-18 | Forensic report generation | IMPLEMENTED — UNVERIFIED | Templates/PDF/provenance tests executed; generation unaudited; not legally admissible |
| FR-19 | Audit trail | IMPLEMENTED — UNVERIFIED | Event model/UI/export; many helper events never called; no tamper evidence |
| FR-20 | Hardware/storage monitoring | PARTIALLY WORKING | One-shot free-space/system info; no continuous monitoring or governor |
| FR-21 | Case import/export | PARTIALLY WORKING | JSON/CSV export; no case import; evidence export is robust |
| FR-22 | Background processing | PARTIALLY WORKING | Examination and analysis queues with recovery; processing service is in-memory only |

## 6. Supported evidence-format matrix

“Text” means readable text extraction and indexing; “metadata” means artifact inventory/hash/timestamps without content interpretation.

| Format group | Registration | Recognition | Content extraction | Metadata | Structured interpretation | Index | Provenance | Completeness / gap |
|---|---|---|---|---|---|---|---|---|
| TXT/LOG/CSV/JSON/XML/HTML | Yes | Yes | Yes | Yes | No structured parse | Yes | Yes | BOM/charset/entity handling; CSV/JSON/XML not parsed structurally |
| PDF | Yes | Yes | Text-layer only | Yes | No | Yes | Yes | Image-only/encrypted PDFs yield no text; no OCR |
| DOCX/XLSX/PPTX | Yes | Yes | Yes, including formulas/hyperlinks | Yes | No cell/slide semantics | Yes | Yes | Damaged parts produce warnings; legacy DOC/XLS/PPT unsupported |
| RTF | Yes | Yes | Conservative visible text | Yes | No | Yes | Yes | Objects/pictures/fields skipped |
| EML | Yes | Yes | Yes | Yes | No per-message artifact | Yes | Yes | Attachments deliberately excluded |
| MSG | Yes | Type only | No | Partial | No | No | Partial | No extractor |
| MBOX | Yes | Yes | Message-level text via EML | Yes | No | Yes | Partial | No attachment/message-level artifact |
| vCard | Yes | Yes | Yes | Partial | No structured contact record | Yes | Yes | Binary properties omitted |
| SQLite | Yes | Yes | Deep profile only | Yes | No schema/WAL/deleted-row analysis | Yes | Yes | Table/row text; no deleted records |
| Browser history | Yes | Heuristic label | Generic SQLite/text | Yes | No dedicated parser | Yes | Partial | No URL/visit-time structure |
| Registry `.reg` | Yes | Type only | **No** (BROKEN) | Partial | No | No | Partial | Absent from byte-buffering/text allowlists |
| EVTX/EVT OS logs | Yes | No parser | No | Partial | No | No | Partial | `.log` text works; no event structure |
| Images/EXIF | Yes | Yes | No | Yes | No | No | Yes | No OCR, no EXIF extraction |
| Audio/video | Yes | Yes | No | Yes | No | No | Yes | No transcription/container metadata |
| RAW/DD/.001+ | Yes | Yes | Via pytsk3 | Yes | Partition/FAT verified; others unverified | Yes | Yes | No end-to-end split-image boundary test |
| EWF/E01/E02 | Yes | Yes | Via pyewf when installed | Yes | No real E01 test in suite | Yes | Yes | `.e03+`/`.EAA` rejected at intake |
| Deleted files | Yes | Yes | Metadata only | Yes | No carving | No | Yes | “Recovered” wording overstates capability |

## 7. Actual test commands and results

### 7.1 Environment

Two Python environments are present. Neither contains every runtime and test dependency:

| Module | System Python 3.12 | Repository `.venv` |
|---|---|---|
| PySide6 | present | present |
| SQLAlchemy | present | present |
| FastAPI / uvicorn | present | present |
| httpx | present | present |
| ReportLab | present | present |
| pytsk3 | present | present |
| pyewf | **absent** | present |
| qdrant-client | present | **absent** |
| pytest | present | **absent** |
| PyMuPDF (`fitz`) | present | absent |
| python-docx | present | absent |

The running worker is launched with `.venv\Scripts\python.exe`. Its `/health` endpoint returned `{"status":"ok","pytsk3":true,"pyewf":true,"ollama":true,"qdrant":true,"embeddings":true}` at audit time. Qdrant `/healthz` returned `healthz check passed`. The GUI/worker split in dependencies is itself an audit finding for reproducibility.

### 7.2 Static checks

Command: `python -m compileall -q app worker tests` using system Python 3.12.
Result: exit code `0`.

Command: `python -m ruff check . --statistics` using system Python 3.12.
Result: `Found 1496 errors`, 324 marked fixable. Dominant categories: 915 `E501` line-too-long, 105 `I001` unsorted imports, 80 `UP037` quoted annotations, 48 `UP017` timezone aliases, 42 `PT018` composite pytest assertions, 40 `N802` invalid function names, 29 `E402` imports not at top, 27 `F401` unused imports and 14 `F821` undefined names. Ruff also reported that the top-level linter configuration in `pyproject.toml` is deprecated. Most findings are style issues; the `F821` findings in model modules are mostly forward references under type checking, while findings in `tests/demo_case/aurora_big/build_image.py` may indicate an untested fixture builder. This is a maintainability and CI-enforcement finding, not proof of a runtime defect.

### 7.3 Automated tests

The repository has 204 `test_*.py` files when counted recursively (194 top-level collected files, 688 test functions by source inventory) and no `verify_*.py` files. `tests/conftest.py` sets `QT_QPA_PLATFORM=offscreen` and writes `IDFA_CONFIG_DIR` to a temporary directory before importing application modules, so the real `%APPDATA%\IDFA\config.yaml` is not used by pytest.

Executed during this audit, using system Python 3.12 because the repository `.venv` lacks pytest:

| Command | Result |
|---|---|
| `python -m pytest -p no:cacheprovider -q tests/test_worker_examination_serialization.py tests/test_dpapi_fail_closed.py tests/test_password_security.py tests/test_case_archive_service.py tests/test_db_schema.py tests/test_config.py` | **41 passed in 10.17 s**, exit 0 (CI portable subset) |
| `python -m pytest -p no:cacheprovider -q tests/test_gui_quick_switcher.py tests/test_gui_case_dashboard.py tests/test_gui_state_stack.py tests/test_case_management_actions.py` | **15 passed in 3.57 s**, exit 0 (CI offscreen GUI subset) |
| `python -m pytest -p no:cacheprovider -q -x` (whole suite) | **1 failed, 2 passed in 5.74 s**, exit 1. `tests/test_ai_connection_routing_unit.py::test_connection_selector_filters_and_keeps_connection_identity` fails with `AttributeError: 'types.SimpleNamespace' object has no attribute '_apply_clean_ui'` at `app/ui/pages/ai_analysis_page.py:1819`. This is a working-tree regression from the local AI-page change; the test uses a `SimpleNamespace` stand-in that does not implement the new method. |
| `python -m pytest -q` (whole suite, first attempt) | Produced `..F...` through 17% and then stalled with negligible CPU; stopped by the auditor. The run is **not** a pass and is not counted as a complete run. A bounded repeat with `--maxfail=8` was started to collect further failures. |

Two earlier external JUnit files in `D:\IDFA` record 7 + 7 targeted tests passing on 26 November 2026. They overlap with neither CI subset. They are evidence for those 14 checks only.

The CI workflow `.github/workflows/portable-quality.yml` defines the two subsets above on Windows and Ubuntu but does not run ruff/mypy, the full suite, packaging or performance. No CI result artifact is present in the repository, and `improvement/gui-polish` is not a push trigger. `docs/GUI_VISUAL_QA.md` sets a release gate requiring Windows offscreen CI to pass; that gate is unproven by repository evidence, although the local equivalent subset passed here.

## 8. End-to-end investigation workflow

An isolated workflow used a fresh `IDFA_CONFIG_DIR`, `APP__DATA_DIR`, a temporary synthetic `.txt` evidence file and Qdrant collection prefix `audit_case_`. It did not open `E:\IDFA_Data`. A separate Python process then re-opened the same data root to check persistence.

| Stage | Result | Detail |
|---|---|---|
| Create case | SUCCEEDED | `AUDIT-0001`, admin created with a chosen password in the isolated DB |
| Register evidence | SUCCEEDED | `E001`, copy-to-store mode, expected SHA-256 `2fb03d96…c3` |
| Verify integrity | SUCCEEDED | MD5 and SHA-256 both matched; custody/audit rows written |
| Examine | SUCCEEDED | `FULL_EXAMINATION` job completed; 1 artifact extracted |
| Index | SUCCEEDED | 1 artifact, 1 chunk, 0 failures |
| Search | SUCCEEDED | Keyword query `SanDisk` returned 1 hit |
| Background analysis queue | SUCCEEDED (enqueue only) | One analysis job was created; the runner was not executed in this script |
| Local AI query | **NOT RUN IN THIS ISOLATED WORKFLOW** | A separate live GUI exact-ID query on the existing Silverline case returned the correct serial and artifact citation; see §10 |
| Create finding | SUCCEEDED | `F001`, linked to the extracted artifact |
| Verify finding | SUCCEEDED | Status `VERIFIED`, verification note stored |
| Generate report | SUCCEEDED | `RPT-0001-20261127-040850`, status `COMPLETED` |
| Audit/custody | SUCCEEDED | 4 audit events, 2 custody events |
| Persistence after fresh process | SUCCEEDED | Reopening the data root showed 1 case, 1 evidence, 1 examination job, 1 artifact, 1 finding, 1 report, 4 audit events and 2 custody events |

Limitations: the isolated workflow was driven through service APIs, not the GUI, and used one text file rather than a disk image. It proves the service chain works; it does not prove the native GUI workflow, real-model AI quality, disk-image examination or report PDF content. The GUI was exercised separately in previous sessions and its light-theme screens were captured, but no new GUI workflow was executed during this audit.

## 9. Security and forensic-correctness findings

### 9.1 Critical findings

1. **Worker API is unauthenticated (P0).** `worker/main.py` exposes `/examine`, `/search`, `/generate`, `/embed`, progress/pause/resume/cancel and extraction endpoints with no `Depends`, token or shared secret. `/examine` accepts a caller-supplied `image_path`; `/generate` accepts provider URLs and keys. The code comment at `worker/main.py:996` explicitly says the worker has no authentication. `IDFA_WORKER_HOST` can override the default loopback bind. Existing tests cannot detect this because no auth contract exists.
2. **Cloud secrets traverse loopback HTTP (P0).** `app/ui/pages/ai_analysis_page.py:1345-1355` decrypts the DPAPI key and posts it in a JSON body to the unauthenticated worker; the worker holds it at `worker/main.py:128-144` and `:1722-1744`. Stored keys are protected, but the runtime transport is not.
3. **No independent source/destination hash verification (P0).** `EvidenceService._copy_to_case_store()` copies bytes, then hashes only the stored copy. There is no source digest comparison after copying. Operator-supplied bag hashes are checked independently, but IDFA does not verify its own copy against the source it read.
4. **AI context budget mismatch (P0).** The GUI can supply 20 artifacts of up to 20,000 characters each while the worker rejects evidence above roughly 18,700 characters. A fully populated analysis request can be rejected instead of answered.
5. **No pre-generation relevance gate (P0).** Only empty retrieval stops a model call. Saved evaluation data shows unanswerable questions reaching the model, and documented abstention counts (4/8) conflict with saved JSON (0/8).
6. **Service-layer authorization gaps (P1).** Case writes are generally guarded, but `CaseService.update_case`, several read services and user-management methods take no actor and rely on the GUI. Last-admin and self-demotion protections are GUI-only.
7. **Audit event gaps (P1).** `log_login`, `log_logout`, `log_case_create`, `log_case_update`, `log_search`, `log_ai_query`, `log_finding_create`, `log_finding_verify` and `log_report_generate` are defined but never called. Report generation, cloud-consent changes and AI queries are unlogged. Audit rows have no hash chain or signature, so “append-only” is convention, not tamper evidence.
8. **JWT subsystem is dead code (P2).** Token creation/verification exists but no production caller uses it; GUI identity is a `User` object in memory and logout has no token revocation. This is acceptable for a local desktop tool but misleading in documentation.
9. **Removed-evidence inconsistency (P2).** Report evidence inventory excludes removed evidence, while artifact/audit appendices still list artifacts derived from it. Verified findings are not invalidated when their source is removed.
10. **Stale/contradictory documentation (P2).** `AGENTS.md` says “no external API keys” while cloud providers are implemented; eval docs say the worker forces CPU while committed HEAD does, but the working tree does not; three branch baselines are documented; abstention and claim-support figures disagree with saved results.

## 10. GUI and usability findings

Static inspection found 21 implemented routes: login/first-run, case management, case overview, evidence, examination, artifacts/search, entities/relationships/timeline/analysis queue, AI analysis, findings, reports, case audit/custody, global audit, user management, five settings panes, tools/diagnostics and quick navigation. No Geo Map route exists in the PySide6 app. The 15 offscreen GUI tests executed in this audit passed, but they assert state/geometry contracts, not rendered pixels.

Concrete GUI defects:

1. **P1 — WORKTREE:** `_apply_clean_ui()` hides `cloud_consent_check` and `save_finding_btn`, but `_on_send()` still requires the consent checkbox and the Findings empty state tells users to save AI answers as findings. Cloud chat and the AI→Findings path are effectively blocked in this working tree.
2. **P1 — HEAD and WORKTREE:** `ArtifactsSearchPage._on_delete_artifact()` uses `self.nav`, but the page is constructed without `nav`; confirming deletion raises `AttributeError` before any service call. No test covers confirmed deletion.
3. **P1 — HEAD:** `ToolsPage.run_diagnostics()` creates an untracked, unstoppable `QThread`; closing during the 11-check diagnostics run can reproduce the Qt abort the thread registry was meant to prevent.
4. **P1 — deployment:** offline `packages/` and `models/` are absent, so the installer and `-Offline` setup cannot succeed from this clone; README and scripts README contradict DEVELOPER_SETUP about Git LFS bundles.
5. **P2:** `ReportsPage.refresh()` silently swallows errors; `EvidencePage.refresh()` has no error path; Global Audit truncates at 500 rows without disclosure.
6. **P2:** Tools database restore derives paths with string replacement and overwrites the live SQLite file while sessions are open.
7. **P2:** Settings exposes an inert “Bcrypt rounds” control and a session-timeout setting that has no effect on the desktop login session.
8. **P2:** READ_ONLY users cannot view physical devices because `_on_devices()` calls `_require_writer()`; case-management “Export selected cases” is plural while the view permits single selection.

No native visual/high-DPI/keyboard sign-off exists. `docs/GUI_VISUAL_QA.md` explicitly says offscreen tests do not prove presentation, DPI scaling, installer or worker lifecycle, and marks the release gate unmet.

## 11. Performance measurements and limitations

All recorded figures come from synthetic evaluation, not real casework, and must be quoted with their conditions.

| Measurement | Value | Conditions / caveat |
|---|---:|---|
| Keyword median retrieval | 3.36 ms (retrieval-only run); 3.55 ms (full run) | 30 answerable queries, 6000/200 chunks, not the 1200/200 default |
| Semantic median retrieval | 842.94 ms / 826.29 ms | Same; embedding call dominates |
| Hybrid median retrieval | 859.58 ms / 850.74 ms | RRF adds ~17 ms over semantic |
| Recall@20 | keyword 12/30, semantic 29/30, hybrid 30/30 | Annotated source-file hit, not answer accuracy |
| Hybrid MRR@14 | 0.7978 | Source-file rank |
| Full direct-Ollama median | 26.13 s overall, 26.125 s answerable, 26.85 s unanswerable | 2048 output tokens, 8192 context, 12 artifacts × 1200 chars, direct Ollama; **one timed-out answer**, which the kit says invalidates the run |
| Quick direct-Ollama median | 15.425 s all, 26.32 s answerable, 5.665 s unanswerable | Reduced subset/settings; 0 timeouts; 4/6 answers had no source marker |

No hash throughput, scan duration, artifact-import rate, memory peak, E01-versus-RAW comparison or desktop GUI response-time measurement is recorded. Claim-support figures quoted in `PROJECT_DETAILS.md` (37 FULL / 3 PARTIAL / 7 UNSUPPORTED of 47 sentences) are **not backed** by the checked-in judging sheet, which has no labels.

## 12. Missing functionality

The following original objectives have no functional implementation in this branch: anomaly detection, Shannon-entropy analysis, credential discovery/review, keyword watchlists, automated contradiction detection, geographic intelligence/EXIF parsing/offline map, file carving, case import, standalone investigation notes, interactive node-edge graph view, continuous hardware/storage monitoring, worker authentication, and cryptographic signing of evidence or reports. Bulk/folder evidence intake is deliberately blocked in the GUI. OCR, speech transcription, MSG extraction, legacy DOC/XLS/PPT extraction, registry `.reg` content extraction and attachments are absent despite format labels that may imply support.

## 13. Prioritized remaining development work

See `docs/PROJECT_COMPLETION_BACKLOG.md`.

## 14. Recommended next implementation task

**SEC-01: authenticate and constrain the worker API.** Add a per-launch shared secret or HMAC to every sensitive worker endpoint, validate loopback binding, and allowlist image/source paths to evidence registered in an active case. This is the smallest change that removes the highest-severity exposure described in §9.1. Acceptance criteria and dependencies are in the backlog.

## 15. Final progress summary

The table counts **feature areas** (the 11 modules requested in the final summary), not individual test cases. Status is assigned by the dominant state of each area after reconciling all workstreams. “Verified” means at least one real executed check in this audit or a preserved executed JUnit result; implementation coverage includes source-level implementations with tests or code evidence.

| Module | Verified | Unverified | Partial | Broken | Blocked | Missing |
|---|---:|---:|---:|---:|---:|---:|
| Application foundation | 4 | 1 | 1 | 0 | 0 | 0 |
| Case management | 2 | 2 | 2 | 0 | 0 | 0 |
| Evidence management | 6 | 0 | 3 | 0 | 1 | 1 |
| Forensic examination | 4 | 2 | 1 | 0 | 0 | 0 |
| Artifact extraction | 5 | 1 | 6 | 1 | 0 | 6 |
| Search and retrieval | 4 | 0 | 3 | 0 | 0 | 0 |
| Entity and graph analysis | 3 | 1 | 2 | 0 | 0 | 0 |
| AI investigation | 2 | 1 | 5 | 1 | 0 | 0 |
| Findings and reports | 4 | 1 | 2 | 0 | 0 | 0 |
| Security and audit | 3 | 2 | 4 | 0 | 0 | 1 |
| GUI and deployment | 0 | 13 | 7 | 1 | 1 | 0 |

Implementation coverage denominator: the 22 original FR items in §5. Verified-working coverage denominator: the same 22 items, counting only those with executed evidence in this audit or preserved JUnit files. From §5, 8 items have at least narrow executed evidence (FR-02, FR-05, FR-07, FR-08 narrow, FR-11 narrow, FR-17 narrow, FR-18 narrow, FR-22 narrow); 6 are partially working; 3 are not implemented as specified; the remainder are implemented but unverified. These percentages describe verification, **not forensic accuracy or answer correctness**.

### Direct answers

- **What is working properly today?** Case creation/archive, evidence registration and hash verification, examination with progress/cancel/pause and interruption recovery, artifact extraction for common text/Office/PDF/email formats, FTS5 + Qdrant hybrid retrieval, deterministic entity extraction, reviewable relationships and timeline, findings with artifact links and verify/reject, templated PDF reports, audit/custody history and local Ollama generation with source blocks.
- **What is implemented but unreliable?** AI abstention, citation support, semantic failure reporting, AI context budgeting, cloud consent in the working tree, bulk intake (disabled), and several GUI refresh/error paths.
- **What important features are missing?** Worker authentication, independent copy verification, anomaly detection, credential scanning, watchlists, contradiction detection, geo intelligence/OCR, interactive graph, case import/notes, and tamper-evident audit.
- **Can IDFA complete a real end-to-end synthetic investigation?** A service-level text-evidence workflow completed case → evidence → integrity → examination → index → search → finding → report → audit, with persistence verified. A full GUI-driven disk-image investigation with validated AI answer was **not** demonstrated in this audit.
- **What should we implement or repair next?** SEC-01, then SEC-02 and INTEG-01, then AI-00/AI-01.
- **What remains before the final-year demonstration?** Resolve the working-tree regressions, pass the full suite and offscreen GUI subset in CI, run the documented synthetic acceptance test on a clean Windows profile, produce a valid evaluation run, and complete the GUI visual checklist.
- **What remains before professional forensic deployment?** Worker/API security, evidence-copy verification, broader filesystem and format validation, tamper-evident audit, reproducible offline packaging, independent claim-level AI validation, documented limits of legal admissibility and a full clean-machine acceptance process.
