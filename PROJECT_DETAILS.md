# Intelligent Digital Forensic AI Assistant — complete project description (report-ready)

## 1. Project identity and purpose

**Name:** Intelligent Digital Forensic AI Assistant (IDFA)
**Repository:** https://github.com/sarvagnasrao/Intelligent-Digital-Forensic-AI-Assistant
**Analysed branch:** `improvement/gui-polish` (native desktop build)
**Institution:** K.S. Institute of Technology (KSIT), Bengaluru, India
**Deployment:** standalone Windows workstation; no cloud service is required for local analysis.

IDFA is a local-first digital-forensics workstation. It registers evidence, records
integrity hashes and custody events, extracts text and metadata from heterogeneous
files and disk images, stores per-case vector indexes, retrieves passages by keyword
and semantic search, and uses a locally hosted language model to answer questions
about the case. Every AI answer is presented as unverified and is accompanied by
source citations so the investigator can check it against the original evidence.

The project was developed to explore whether a single offline workstation can support
the investigation workflow — intake, preservation, examination, correlation and
reporting — without sending case material to a third party.

## 2. Problem statement and objectives

A digital investigation may involve computers, phones, images, logs and documents.
Keyword search alone fails when the investigator does not know the exact wording;
language models alone can invent facts. The system was built around six objectives:

1. **O1 — integrity at intake:** hash each item on registration and allow re-verification.
2. **O2 — usable text without silent loss:** extract text from supported formats and record failures.
3. **O3 — case separation:** keep each case's evidence and index logically separate.
4. **O4 — dual retrieval:** retrieve by meaning (dense vectors) and by exact identifier (lexical search).
5. **O5 — local, grounded answers:** answer from retrieved passages with a local model and decline when retrieval is empty.
6. **O6 — traceability:** show which evidence was supplied to the model and cite it in the answer.

The implementation status of these objectives is discussed in Section 10.

## 3. System architecture

IDFA is a **two-process desktop application** running on one Windows machine:

- **PySide6 GUI** (native desktop) — case management, evidence intake, examination control,
  search, AI chat, findings, reports, audit and settings.
- **FastAPI worker** on `127.0.0.1:8000` — forensic extraction, disk-image traversal,
  embedding calls, generation calls and health probes. The GUI talks to it over HTTP.
- **SQLite database** at `%APPDATA%/IDFA`-configured data root — cases, users, evidence,
  hashes, custody events, artifacts, jobs, entities, findings, timeline, reports and audit events.
- **Qdrant server** at `127.0.0.1:6333` — per-case collections named `idfa_case_<case_id>`.
- **Ollama** at `127.0.0.1:11434` — `all-minilm` embeddings and `phi3:mini` generation.
- **Evidence store** — reference files plus per-case folders; split raw image sets are
  read in place.

Long operations run on background Qt threads and worker threads so the interface
remains responsive. The GUI exposes service classes to pages through dependency
injection rather than allowing pages to manipulate database models directly.

## 4. User interface and workflow

Top-level navigation: **Case Management, Global Audit, Tools, User Management, Settings**.

Inside a case:

| Area | Pages | Purpose |
|---|---|---|
| Overview | Case overview | Counts of evidence, artifacts and indexed/searchable text; entry points to verification, examination and search |
| Evidence & Examination | Evidence | Register files or images, verify integrity, view metadata and custody events |
|  | Examination | Select evidence, choose an operation and preset, start/monitor jobs, inspect logs and results |
| Explore | Artifacts & Search | Keyword, Semantic and Hybrid search over extracted artifacts |
|  | Entities & Timeline | Entity relationships and chronological events |
| Investigation | AI Analysis | Question box, automatic evidence retrieval, cited answers, retrieved-evidence panel; the interface was simplified so no mode/model/advanced options are shown |
|  | Findings | Record and review investigator findings linked to artifacts |
| Report & History | Reports | Generate, list and store reports; import/export templates |
|  | Audit & Custody | Review audit events and chain-of-custody records |

The AI page was redesigned during this work: the model selector, question-mode selector,
entity-graph toggle, cloud-consent toggle, model hint and "Save as Draft Finding" button
were removed from view. Every question now automatically runs in evidence-search mode.

## 5. Evidence ingestion and forensic acquisition

- **Registration:** each file is assigned an evidence ID (e.g. `E001`), its type and
  MIME type are detected, and SHA-256 and MD5 hashes are stored with the record.
  Evidence may be reference-only (`copy_to_store=False`) or copied into a case folder.
- **Integrity:** `verify_integrity()` recomputes hashes and records custody events.
  The Evidence page exposes "Check files" and "Verify integrity" actions.
- **Supported text-like formats:** plain text, CSV, JSON, XML, HTML, EML, Office
  documents (DOCX/XLSX/PPTX), PDF and SQLite databases. Images are summarised from
  metadata; there is no OCR or speech transcription in this build.
- **Disk images:** raw/DD/IMG images are traversed with `pytsk3`; EWF/E01 images are
  handled with `pyewf`. Partition and filesystem records, MACB timestamps and
  file content are recovered.
- **Split raw images:** a set of contiguous `.001`, `.002`, … segments is resolved by
  `worker/main.py::_raw_image_parts()` into one addressable image through
  `SegmentedRawImgInfo`. Any selected segment opens the whole set; a missing segment
  is reported explicitly. Two validated sets were produced for testing: a 1.47 MB
  three-part set and a 315 MB four-part set.
- **Examination operations:** filesystem detection, file traversal, full examination
  and file extraction; presets such as Fast/Accurate control extraction parameters.
  Jobs record status, progress, elapsed time, ETA, results and logs.

## 6. Text extraction, chunking and storage

The active configuration on the evaluation machine uses **6000-character chunks with
200-character overlap** (the code default is 1200/200). `app/artifacts/service.py::chunk_text()`
uses a sliding window with a preference for line or sentence boundaries.

Embeddings are generated **locally** by Ollama's `all-minilm` model through
`/api/embed`; each vector has 384 dimensions. Vectors are stored in Qdrant with cosine
distance. Each point carries `case_id`, `artifact_id`, `source_path`, `text` and
`chunk_index`. Point IDs are deterministic (UUID5 over case/artifact/chunk), so
re-indexing replaces points instead of duplicating them. The desktop branch does not
perform the older web build's embedder-provenance refusal.

## 7. Retrieval and question answering

1. **Keyword retrieval:** SQLite FTS5 (BM25) over artifacts, limit 50.
2. **Semantic retrieval:** Qdrant cosine search, limit 20.
3. **Hybrid:** reciprocal-rank fusion with `k = 60`; no exact-term IDF re-ranking exists
   in this build.
4. **Gate:** the only programmatic abstention check is empty retrieval — the model is
   not consulted if nothing is retrieved. There is no lexical term-overlap gate and no
   cosine score floor.
5. **Prompting:** up to 12 artifacts of 1200 characters each in the full evaluation
   profile. Grounding guidance is included for analysis mode.
6. **Generation:** `phi3:mini` via Ollama, 8192-token context ceiling, request-supplied
   temperature and token limit, no fixed seed. The worker currently sends
   `num_gpu = 0`, so inference is CPU-only unless the direct-Ollama evaluation path is used.
7. **Citations:** the prompt asks for `[Source n]` markers; the worker validates them
   and returns a citations list displayed by the GUI. There is no application-generated
   "Sources" footer, no returned point IDs and no run-time claim-level grounding check.

## 8. Reporting

The Reports page offers built-in templates, including `court-admissible-v1`, whose
sections are: cover, authority scope, examiner declaration, case summary, methodology,
evidence, examinations, artifacts, findings, limitations, certification, integrity and
audit trail. Templates can be imported and new reports generated and stored.

A **court-ready external report template** was produced as part of this work:
`forensic_case_kit/COURT_READY_FORENSIC_REPORT_TEMPLATE.docx`. It adds a formal evidence
inventory, chain-of-custody register, tools/environment validation table, integrity
verification table, findings table, AI-assistance disclosure, limitations, opinion,
signed declaration, annexure index, electronic-record certificate fields and hash manifest.
The accompanying `LEGAL_FORMAT_RESEARCH.md` summarises NIST IR 8387, NIST SP 800-86,
ISO/IEC 27037 and the Indian Bharatiya Sakshya Adhiniyam, 2023 position, with an
explicit caveat that statutory wording must be verified by counsel.

## 9. Security and access control

- Role-based access: **Admin**, **Investigator** and **Read-only**; write operations are
  gated by `user_can_write_case()`.
- Authentication with JWT and bcrypt password hashes; inactive users are rejected.
- Per-case access records restrict visibility for non-admin users.
- Cloud/API credentials in configuration are protected with Windows DPAPI.
- Normal retrieval and generation call only localhost services; optional cloud AI
  connections and model/package downloads can reach the network, so the supported
  claim is **local inference**, not certified air-gap operation.

## 10. Implementation status (honest summary)

| Element | Status |
|---|---|
| SHA-256/MD5 at intake, re-verification and custody events | Implemented |
| Cryptographic signing of evidence | Not implemented |
| Format-aware extraction for listed text/Office/PDF/EML/SQLite formats | Implemented |
| OCR, speech transcription, 110-type extension registry | Not implemented |
| Boot-sector truncation pre-check for raw images | Not implemented; split images are supported |
| Adaptive chunking / resource governor | Not implemented in desktop build |
| Ollama local embeddings | Implemented; no provenance guard |
| Per-case Qdrant collections | Implemented; isolation by prefix and payload filter |
| Hybrid FTS5 + Qdrant retrieval with RRF | Implemented; effective limits 50/20, not top-14 |
| Local LLM generation | Implemented with `phi3:mini`, 8192-token cap |
| Abstention | Partly implemented: empty-result gate only |
| Source attribution | Citation-level via `[Source n]` markers |
| Claim-to-source validation | Not implemented at run time |
| Audit trail | Implemented; tamper resistance not examined |
| Air-gap operation | Not established |

## 11. Evaluation dataset and procedure

A controlled synthetic corpus was used, not real casework and not a public benchmark:

- **Case A:** 36 text/log/CSV files (~219 kB), 13 hand-written evidence-like documents
  and 23 generated background records. With the active 6000/200 settings it yields
  **66 chunks** (the older 700/120 web-app settings produced 393 chunks).
- **Case B:** 4 files with disjoint marker strings.
- **Queries:** 30 answerable (12 identifier, 18 paraphrase), 8 unanswerable, 5 cross-case probes.
- **Ground truth:** one gold span per answerable query; three identifiers also have an
  alternative file; a validator confirms gold spans and cross-case isolation.
- **Procedure:** both cases are indexed into an isolated temporary Qdrant store using
  the project's own `chunk_text()` and `SearchService.index_artifacts()`; keyword,
  semantic and hybrid retrieval and the local LLM are all exercised; median latency is
  recorded over repeated runs.

## 12. Measured results

| Retriever | Recall@1 | Recall@5 | Recall@14 | Recall@20 | MRR |
|---|---:|---:|---:|---:|---:|
| Keyword (FTS5/BM25) | 12/30 | 12/30 | 12/30 | 12/30 | 0.400 |
| Semantic (all-minilm) | 13/30 | 21/30 | 26/30 | 29/30 | 0.5673 |
| Hybrid (RRF) | 22/30 | 26/30 | 29/30 | 30/30 | 0.7978 |

- Keyword is perfect on 12/12 identifiers but finds 0/18 paraphrases.
- Semantic finds 18/18 paraphrases at k=20 and 11/12 identifiers.
- Hybrid covers both slices and reaches 30/30 at k=20.
- Median retrieval latency: keyword **3.55 ms**, semantic **826.29 ms**, hybrid **850.74 ms**.
- Median end-to-end answer latency: **26.13 s** (one timed-out answer excluded).
- Cross-case leakage: **0** over five probes; markers found in own case 5/5; mismatched
  case ID against another case's collection returned 0 results.
- Programmatic abstention fired **0 of 8** on unanswerable questions because no lexical
  gate or score floor exists; the model was consulted for all eight.
- Automated claim check over 47 answer sentences: 37 FULL (78.7%), 3 PARTIAL (6.4%),
  7 UNSUPPORTED (14.9%), 0 CONTRADICTED. Blind human judgement was not performed.

## 13. Demonstration case created in the application

A large synthetic case, **OPERATION SILVERLINE**, was generated and loaded into the
running application database:

| Case | Evidence | Artifacts |
|---|---:|---:|
| `IDFA-2025-0314-SILVERLINE` | 1,253 | 1,255 |
| `IDFA-2025-0314-CASE-B` (decoy) | 5 | 5 |
| `T1` (test case from earlier checks) | 0 | 0 |

The Silverline corpus contains workstation HDD exports, an archive-server SSD export,
two mobile-phone extractions, a memory capture and two split raw image sets. Its
generator (`forensic_case_kit/build_case.py`) and validator (`validate_case.py`) are
deterministic; `validate_case.py` reports zero errors on the planted answers.

## 14. Screenshots for the report

Curated captures are in `paper_snapshots/`: Case Management, Evidence, Examination,
Artifacts & Search, cleaned AI Analysis, AI processing, Reports and case overview.
The report document `Revised_Paper_results.docx` includes the cleaned AI page and the
in-progress AI processing screenshot as Figures 7 and 8.

## 15. Current limitations

- Synthetic, small corpus; queries were authored with the corpus, favouring lexical overlap.
- The worker forces CPU inference (`num_gpu=0`) despite an available GTX 1050 Ti;
  GPU use requires the direct-Ollama evaluation path or a code change.
- `build_fts_query()` passes natural-language queries containing "and" through as FTS5
  syntax, causing `fts5: syntax error near '?'` for some questions.
- `semantic_search()` swallows all exceptions and returns `[]`, so failures look like
  "no evidence".
- Attribution is citation-level, not per-claim; answers still require investigator review.
- Air-gap status is not established; no packet capture was performed.
- Blind human claim labelling and larger-corpus evaluation remain future work.

## 16. Future work

Enable configurable GPU offload in the worker; add a lexical/score-based abstention gate;
add per-claim citations and entailment checking; test case isolation at the API level;
capture traffic to verify offline operation; evaluate on real or larger prepared corpora
with independent annotators; extend evaluation to binary and disk-image evidence;
and generate signed chain-of-custody documents from the court-ready template.

## 17. Key source locations

| Concern | Files |
|---|---|
| GUI shell and navigation | `app/ui/main_window.py`, `app/ui/pages/*.py` |
| Case, evidence and examination services | `app/cases/`, `app/evidence/`, `app/examination/` |
| Search, indexing and artifacts | `app/artifacts/service.py`, `app/artifacts/models.py` |
| AI retrieval/answer GUI and worker | `app/ui/pages/ai_analysis_page.py`, `worker/main.py` |
| Device detection (shared with eval kit) | `inference_device.py` |
| Report generation and templates | `app/reports/`, `app/ui/pages/reports_page.py` |
| Evaluation kit | `eval_kit/`, `forensic_case_kit/` |
| Database and migrations | `app/db/`, alembic migrations |
