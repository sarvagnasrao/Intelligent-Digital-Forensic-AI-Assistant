# IDFA: complete system design and execution plan

**Date:** 2026-12-08 · **Base:** `improvement/gui-polish` (`9ff5fb9`) · **Status:** proposal, not yet approved

How to read this: Part A is the system **as built**. Part B is the **proposed** design.
Part C is how to execute it. Estimates, targets and score values are proposals, not measurements.

---

## 1. Purpose and scope

**One line:** a local, AI-assisted forensic workbench that helps an investigator find and
connect evidence faster, without the data leaving their machine.

**Principle:** the software suggests, the investigator decides, and every statement can be
traced back to a file, an offset or record, and a hash.

**Users**

| Role (`UserRole`) | Does |
|---|---|
| `INVESTIGATOR` | Creates cases, adds evidence, examines, reviews leads, writes findings and reports |
| `ADMIN` | Also manages users, settings and all cases |
| `READ_ONLY` | Views. Must not be able to change anything (not true everywhere today) |

**In scope:** disk and storage images (raw, split, E01) from computers and removable media.

**Out of scope:** live acquisition, hardware write blocking, memory forensics, phone
extraction, malware analysis, multi-machine or server use, and any claim of court certification.

**Workflow the product serves**

Create case → register evidence (copy and hash) → verify → examine → analyse → review leads →
search and ask → record findings → verify findings → report.

---

## 2. Requirements

### Functional

| ID | Requirement | State today |
|---|---|---|
| F1 | Cases with owner, assignee, status, archive | Works; non-admin create is broken |
| F2 | Evidence intake with copy, SHA-256 and MD5, custody trail | Works; source file is not hashed separately |
| F3 | Partition and file system analysis, file walk, hashing, text extraction | Works with defects (section 5) |
| F4 | Keyword, regex, semantic and hybrid search | Works with defects |
| F5 | Questions answered from case evidence with sources | Works; support for each claim is not checked |
| F6 | Entities, relationships, timeline | Works; timeline holds file times only |
| F7 | Findings with verification workflow | Works |
| F8 | PDF/HTML/JSON reports | Works; custody and hashes are incomplete |
| F9 | Parse user activity (web, deleted files, USB, programs run) | **Missing** |
| F10 | Ranked leads with reasons and sources | **Missing** |
| F11 | Watchlists, bookmarks and tags | **Missing** |

### Non-functional (proposed targets)

| ID | Target |
|---|---|
| N1 | Runs on one Windows 10/11 laptop, 16 GB RAM, with no internet after setup |
| N2 | Evidence is never modified and never executed |
| N3 | No silent loss: every skipped, truncated or failed item is recorded and visible |
| N4 | Re-running any step gives the same rows, not duplicates |
| N5 | The UI stays responsive during every long operation |
| N6 | A 1.5 MB demo image goes from intake to leads in under 2 minutes (LLM name extraction off) |
| N7 | Every important action is in the audit log |

### Constraints

Python 3.12, PySide6, SQLite, native Windows, no Docker. Cloud AI stays optional and off by
default, and needs per-case consent.

---

# Part A: the system as built

## 3. Architecture

```mermaid
flowchart LR
  subgraph GUI["GUI process (PySide6)"]
    P[Pages] --> S[Services]
    R[Analysis runner<br/>4 s timer, one thread]
  end
  S --> DB[(SQLite + FTS5)]
  R --> DB
  S --> FS[(Case folder<br/>evidence copies, reports)]
  S -- HTTP :8000 --> W[Worker, FastAPI<br/>pytsk3 / pyewf]
  W -- read only --> FS
  W --> O[Ollama :11434]
  W --> Q[(Qdrant :6333)]
  S -- search --> Q
  S -- embeddings --> O
  S -. embeddings, optional .-> C[OpenAI-compatible cloud]
  W -. generation, optional .-> C
```

| Module | Responsibility |
|---|---|
| `app/auth`, `app/cases` | Users, PBKDF2 passwords, case access rules |
| `app/evidence`, `app/devices` | Intake, hashing, custody, device grouping |
| `app/examination` | Jobs, worker calls, import of results |
| `app/artifacts` | Artifacts, chunking, indexing, search |
| `app/analysis` | Entity, timeline and relationship jobs |
| `app/findings`, `app/reports`, `app/audit` | Findings, report generation, audit and custody |
| `app/ui` | Global shell (5 pages), case shell (9 pages), theme |
| `worker/` | Disk reading, extraction, embeddings, generation |

## 4. Data model, interfaces and flows

### Tables (from the SQLAlchemy models)

| Group | Table | Key columns |
|---|---|---|
| People and cases | `users` | username, password_hash, role, is_active |
| | `cases` | case_id, title, status, priority, created_by_id, assignee_id, archived_at, cloud_ai_consent_at |
| Evidence | `evidence` | evidence_id, case_id, source_path, stored_path, size_bytes, status, removed_at |
| | `evidence_hashes` | evidence_id, algorithm, hash_value, is_reference, match_result |
| | `custody_events` | evidence_id, event_type, performed_by_id, source/destination_location |
| | `physical_devices`, `device_evidence_links` | grouping of evidence by device |
| Examination | `examination_jobs` | job_id, evidence_id, operation, parameters_json, status, progress |
| | `examination_results` | job_id, result_type, content_json, artifact_count |
| Artifacts | `artifacts` | artifact_id, evidence_id, examination_job_id, artifact_type, name, source_path, source_offset (inode), content_text, content_hash, created/modified/accessed_time, metadata_json, index_status |
| | `artifact_chunks` | artifact_id, chunk_index, char_start/end, text, vector_id |
| | `entities` | artifact_id, entity_type, value, normalized_value, offsets, extractor |
| | `timeline_events` | artifact_id, entity_id, timestamp, certainty, event_type, source |
| | `artifacts_fts` | FTS5 over artifact_id, case_id, content_text, name, source_path (trigger-synced) |
| Analysis | `analysis_jobs` | examination_job_id, status, stage, counts |
| | `entity_relationships` | kind, left/right value, score, artifact_ids_json, status |
| Output | `findings`, `finding_artifact_links` | status, origin, ai_* fields, relevance |
| | `reports` | format, status, file_path, included_sections_json |
| | `ai_chat_messages`, `audit_events` | chat history; audit trail |

Schema changes today: `init_db` runs `create_all`, repairs columns with `ALTER`, builds FTS,
then stamps Alembic head (`008`). Migrations are therefore mostly not what upgrades a database.

### Worker API (`worker/main.py`)

| Method and path | Purpose |
|---|---|
| `GET /health` | Dependency status |
| `POST /examine` | Run an operation: case_id, evidence_id, image_path, operation, job_id, parameters |
| `GET /examine/{id}/progress` | Progress |
| `GET /examine/{id}/batch`, `POST /examine/{id}/batch/{seq}/ack` | Stop-and-wait transfer, 100 artifacts per batch |
| `POST /examine/{id}/cancel`, `/pause`, `/resume` | Control |
| `POST /extract-artifact` | Export one file by inode |
| `POST /embed`, `/search`, `/generate` | AI |

Operations: partition_analysis, filesystem_detection, file_traversal, file_extraction,
deleted_recovery, full_examination. `metadata_extraction` is listed in the GUI's enum but the
worker has no branch for it and answers "Unknown operation". Profiles (Fast, Balanced, Deep)
differ in one switch, `deep_extraction` (SQLite row text).

### Flows

1. **Intake:** permission check → group split parts → exclusive-create copy into the case
   folder → hash the copy → hash, custody and audit rows.
2. **Examination:** GUI creates a job → worker walks each partition, streams SHA-256, extracts
   text (text, JSON, HTML, Office, PDF, email, RTF, vCard, SQLite) → GUI pulls batches,
   upserts artifacts, acknowledges. Scans run one at a time.
3. **Analysis (per examination):** regex entities → file-time timeline → optional LLM names
   (kept only if the quote is literally in the source) → relationship rebuild.
4. **Search:** FTS5 (BM25) and Qdrant (1200/200 chunks, 384 dimensions, best chunk per
   artifact), fused with Reciprocal Rank Fusion, k=60.
5. **Ask:** retrieve → up to 20 sources (30 with relationship expansion) → worker builds a prompt labelled `[Source N]` →
   checks that N is in range → answer may be saved as an AI-suggested finding.

## 5. Known gaps

Found by reading the code. **V** = I confirmed it myself; **R** = reported by a review agent
(a second agent re-read G10–G16 in the code), still to be reproduced before fixing.

| # | Gap | | Phase |
|---|---|---|---|
| G1 | Deleted File Recovery results are never imported | V | 1 |
| G2 | Artifacts are matched by path only, so same-path files overwrite each other | V | 1 |
| G3 | One unexpected extraction error aborts the whole scan | V | 1 |
| G4 | Failed semantic search looks like "no results" | V | 1 |
| G5 | Type filter returns nothing; lowercase "and/or/not" act as operators | V | 1 |
| G6 | Non-admin investigators cannot create cases | V | 1 |
| G7 | "Open file" in the evidence detail pane can run evidence | V | 1 |
| G8 | Report templates are rendered without a sandbox (code execution) | V | 2 |
| G9 | Login, search, AI query and report audit helpers are never called | V | 2 |
| G10 | Worker accepts requests from any local process | R | 2 |
| G11 | Several services do not check permissions; database restore open to any role | R | 2 |
| G12 | Reports keep artifacts of removed evidence, omit custody rows, carry no report file hash | R | 2 |
| G13 | Cloud query embedding skips case consent | R | 2 |
| G14 | Client limits allow requests the worker then refuses as too large; chat and raw modes are not checked | R | 6 |
| G15 | Re-running with a lighter profile erases Deep results; deleting a job can remove re-assigned artifacts | R | 2 |
| G16 | Crashed analysis jobs stay "running" | R | 2 |
| G17 | Test baseline, run file by file: 184 of 194 files pass. 2 need the real demo images, 5 call `enqueue_for_examination` without `created_by`, 1 passes a stand-in user without `is_active`, `test_qt_shutdown.py` has a failure and exits 127, and `test_bulk_evidence_intake.py` does not finish within 90 s | V | 0 |
| G18 | The Metadata Extraction operation is not implemented in the worker | V | 2 |

---

# Part B: proposed design

## 6. Approaches

### How to extract user activity

| Option | Gain | Cost |
|---|---|---|
| **A. Own small parsers producing structured records (recommended)** | Feeds timeline, leads and search; testable; explainable in a viva | We write and test each format |
| B. Dump parsed data into artifact text only | Quickest | No reliable timeline or rules |
| C. Run external tools (Plaso, RegRipper) | Wide coverage | Heavy install, hard to ship and explain |

### What to take from `release/idfa-desktop`

That branch has browser, EXIF, registry, event log, media and OCR parsing in
`worker/extended_extraction.py`, plus watchlists, leads and cloud analysis. At a glance it
still contains the code behind G1, G2, G3, G6, G7, G8 and the type-filter half of G5. I found no test that names its
parser functions, and I have not run it. Most of its parsers return capped text; the `.reg` export and event XML parsers return
records and are the easiest to reuse.

**Recommendation:** stay on `gui-polish`, reuse its parsing logic file by file as a starting
point, with new tests. Do not merge the branch or copy its migrations (009–027).

## 7. Target architecture

Same two processes. Three additions.

```mermaid
flowchart LR
  W[Worker file walk] --> PA[worker/parsers]
  PA --> IMP[Examination import]
  IMP --> AR[(artifacts)]
  IMP --> AC[(activity_records)]
  AC --> TL[(timeline_events)]
  AC --> TR[Triage rules]
  AR --> TR
  WL[(watchlists)] --> TR
  TR --> LD[(leads)]
  LD --> UI[Leads page] --> FD[(findings)]
```

New code: `worker/parsers/`, `app/activity/`, `app/triage/`, `app/ai/claim_check.py`,
`app/ui/pages/leads_page.py`.

### 7.1 Parser contract

```python
@dataclass(frozen=True)
class ActivityRecord:
    kind: str                 # web_visit, web_download, file_recycled, usb_device,
                              # program_run, recent_file, logon
    occurred_at: str | None   # ISO 8601 UTC; None if the source has no time
    actor: str | None         # user profile or account
    subject: str              # URL, path, device or program
    details: dict             # includes the raw timestamp value
    source_ref: str           # table and row, registry key, or record number; stable

@dataclass
class ParseResult:
    parser: str
    version: str
    status: str               # parsed | partial | failed | unavailable
    records: list[ActivityRecord]
    warnings: list[str]

class Parser(Protocol):
    name: str
    version: str
    def matches(self, path: str, header: bytes) -> bool: ...
    def companions(self, path: str) -> list[str]: ...   # e.g. History-wal, hive .LOG1
    def parse(self, file: Path, companions: dict[str, Path], source_path: str) -> ParseResult: ...
```

Rules: parsers read a temporary copy, never execute content, never raise out of `parse`, and
report truncation as `partial`. A missing library gives `unavailable`, not empty success.

Worker change needed: today only files with a text extension are kept in memory; other files are
only hashed. Files a parser matches must be written to a temporary folder, together with their
companion files, in both the walk and the single-file path.

| Parser | Source on disk | Dependency | Priority |
|---|---|---|---|
| Browser history and downloads | Chrome/Edge `History`, Firefox `places.sqlite` (plus `-wal`) | stdlib | Core |
| Recycle Bin | `$Recycle.Bin/<SID>/$I*` | stdlib | Core |
| File type by content | first bytes of every file | stdlib | Core |
| USB devices | `SYSTEM` hive, `USBSTOR` | python-registry | Core |
| Programs and recent files | `NTUSER.DAT` UserAssist, RecentDocs | python-registry | Core |
| Logons | `Security.evtx` 4624, 4625 | python-evtx | Stretch |
| Archive and attachment contents | ZIP, email | stdlib | Stretch |
| Text in images | images, scans | Tesseract | Stretch |

### 7.2 Transfer and storage

Each artifact dictionary from the worker gains an optional `activity` key holding a
`ParseResult`. The importer updates that artifact's records by `source_ref` in the same
transaction, so record IDs stay stable. A `failed`, `unavailable` or lighter run never removes
records from a better one. A readable rendering, headed `[derived by <parser>]` with no version
(a text change drops entities and reviews), is stored in `content_text`, so search and AI can
use it.

Batches must also be limited by size and record count: the GUI's batch fetch gives up silently
after 3 s and the worker waits 120 s for an acknowledgement.

### 7.3 New tables and columns

```text
activity_records(id, case_id, evidence_id, artifact_id FK cascade, kind, occurred_at,
                 actor, subject, details_json, parser, parser_version, source_ref,
                 created_at)
    unique(artifact_id, parser, source_ref); index(case_id, kind, occurred_at)
watchlists(id, case_id, name, created_by_id, created_at)
watchlist_entries(id, watchlist_id FK, kind[keyword|email|domain|sha256|filename], value)
leads(id, case_id, rule_id, rule_version, score, title, reason,
      status[new|accepted|dismissed], dedupe_key, finding_id, reviewed_by_id,
      reviewed_at, created_at)
    unique(case_id, dedupe_key)
lead_sources(id, lead_id FK cascade, artifact_id FK, activity_id FK null, excerpt)
bookmarks(id, case_id, artifact_id FK, tag, note, created_by_id, created_at)
audit_events  + prev_hash, row_hash
reports       + file_sha256
```

Foreign keys are enforced, so every new reference states what deletion does: records,
bookmarks and lead sources cascade with the artifact; `lead_sources.activity_id` is set to null.
The manual purge in `app/artifacts/service.py` must be extended to match.

New tables are created by `create_all`. New columns need an `ALTER` repair in `init_db`, which
today repairs only `evidence` and `cases`, only logs failures, and still stamps Alembic head.
Add `audit_events` and `reports`, and do not stamp after a failed repair.
Add one Alembic revision (`009`) for the same changes, and test upgrading a copy of an
existing database.

### 7.4 Timeline

Keep `timeline_events`. Add rows with `source="activity"` and `event_type=kind`; metadata
holds the activity record ID. The rebuild today deletes only `source="artifact"` rows, so it
must delete `activity` rows too. Store UTC,
display local time with the zone shown, and add filters by kind, evidence and date range.

### 7.5 Triage leads

Deterministic rules. No model decides what is suspicious. A lead means "look at this", never
"this proves something".

| Rule | Fires when | Score |
|---|---|---|
| `watchlist_hit` | A watchlist value appears in an artifact or record | 90 |
| `type_mismatch` | Content type contradicts the extension | 60 |
| `run_from_user_folder` | A program ran from Downloads, Temp or removable media | 60 |
| `usb_then_access` | Files accessed within 1 hour of a USB connection | 50 |
| `shared_across_evidence` | A strong identifier appears in two or more evidence items | 50 |
| `deleted_document` | A deleted entry is a document, archive or database | 40 |
| `risky_download` | A downloaded executable, script or archive | 30 |

Each rule is a pure function `(CaseSnapshot) -> list[LeadDraft]`, with a `reason` sentence
built from the actual values and at least one source. Ranking is by highest score, then newest.
`dedupe_key = rule_id + normalised sources`, so a rebuild keeps the investigator's accept or
dismiss decision. Accepting a lead creates a draft finding with its sources linked.

Analysis stages become: entities → timeline → names (optional) → relationships →
**watchlists → leads**.

Two constraints from the code. Entity extraction keeps at most 60 per artifact, so rules and
watchlists read `activity_records` and artifact text directly. An examination gets only one
analysis job, so changing a watchlist needs its own "re-run triage" action.

`type_mismatch`, `run_from_user_folder` and `usb_then_access` need phase 5 data and are added
then; phase 4 ships the other four.

### 7.6 Checking AI answers

1. Fit sources to the real context budget; say how many were left out.
2. If nothing passes a minimum relevance (tested on semantic and keyword scores before fusion,
   because fused scores only reflect rank), answer "not enough evidence" without calling the model.
3. Split the answer into sentences. A sentence is **supported** only if it cites a source and
   every identifier in it (email, URL, path, hash, IP, date, amount) appears literally in a
   cited source. Others are marked **unverified** on screen and in saved findings.
4. Link as `supports` only the sources the answer cited.

This catches invented identifiers. It does not prove a sentence is true, and the UI says so.

### 7.7 Security and defensibility

| Area | Design |
|---|---|
| Worker access | Worker writes a random token at start to `%LOCALAPPDATA%\IDFA\run\worker.token`; every route except `/health` requires it; check the `Host` header. Does not stop a process already running as the same user |
| Paths | The GUI sends the worker an allow-list (evidence root and registered sources, including the split-image fallback), since the worker has no database |
| Cloud consent | Query embedding checks case consent, as indexing does |
| Templates | `jinja2.sandbox.SandboxedEnvironment`, with a test using a hostile template |
| Permissions | One `require_case_read/write(user, case_id)` check inside services, not only in pages |
| Database tools | Admin only, validated, audited, and use SQLite's backup API |
| Audit | Call the existing helpers; chain `row_hash = SHA256(prev_hash + canonical row)`, hashing copies of case and user IDs because those columns can be set to null; older rows are outside the chain, which starts at a recorded point; add a verify action; print the latest hash in each report. Detects edits; cannot stop someone who rewrites the whole chain |
| Reports | Exclude removed evidence's artifacts; list evidence hashes and `custody_events`; store the report's SHA-256 |
| Evidence content | Treat as hostile: size limits on extraction, archive depth limit, never open with a handler |
| Prompt injection | Evidence text is delimited as data; output has no actions; claim check applies |

### 7.8 Screens

- **Leads** (new, first case page after Overview): ranked list; each row shows reason, sources,
  Open source, Accept, Dismiss.
- **Artifacts:** bookmark and tag; filter by tag.
- **Entities & Timeline:** activity kinds and filters.
- **AI Analysis:** per-sentence supported or unverified marks.
- **Overview:** open leads, parser coverage, warnings.

All long work stays on tracked threads (`app/ui/qt_threads.py`).

### 7.9 Errors

Every operation ends as `completed`, `completed with warnings`, or `failed` with a plain reason.
Warnings count unreadable files, unsupported formats and unavailable parsers. A failed
component must never look like an empty result.

---

# Part C: execution

## 8. What is needed

### On this machine now

| Item | State |
|---|---|
| i7-7700HQ (4 cores), 15.9 GB RAM, GTX 1050 Ti | Present; model speed not measured |
| Python 3.12.10, PySide6 6.8.3, SQLAlchemy, FastAPI, pytsk3, pytest, ruff, mypy, Git LFS, Inno Setup 6 | Present |
| Project `.venv` | Missing |
| `pyewf` (E01 support) | Missing |
| Ollama program | Missing; `phi3:mini` and `all-minilm` manifests are in `E:\OllamaModels` |
| Qdrant program | Missing |
| python-registry, python-evtx | Missing |
| Demo images | Git LFS pointers only. Four are 1.5 MB, two are 315 MB |
| `%APPDATA%\IDFA\config.yaml` | Points to `D:/IDFA`, which does not exist |
| Free space | C: 22.5 GB, E: 474 GB |

Downloads and installs need your go-ahead.

### Setup (phase 0)

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\pip install -r requirements.txt pytest pytest-qt pytest-asyncio ruff mypy
```

```powershell
git lfs pull --include="tests/demo_case/aurora_fiction/*,tests/demo_case/aurora_expanded/*,tests/demo_case/harbor_fiction/*,tests/fixtures/legacy_demo/*"
```

Then install Ollama and Qdrant, set `OLLAMA_MODELS` to `E:\OllamaModels`, choose a data folder
on E:, and check `curl.exe -s http://127.0.0.1:8000/health`.

### Test data

- The existing synthetic images, for regression.
- A new synthetic **Windows** image with planted browser history, recycled files, registry
  hives and renamed files, plus an answer key listing what was planted. Building an NTFS image
  needs administrator rights or a virtual machine.
- Optionally a public training image (for example from NIST CFReDS), after checking its terms.
- Never real personal data.

## 9. Roadmap

Assumes about four contributors (the Git history has four authors) learning as they go.
Effort is a rough guess in person-days.

| Phase | Work | Days | Done when |
|---|---|---|---|
| 0 | Setup; fix or isolate the failing and hanging tests (G17) | 3 | App runs a demo case end to end; baseline recorded |
| 1 | G1–G7 (see the batch 1 design); do G2 before G1 | 5 | Each has a test that failed before and passes now |
| 2 | Section 7.7 (includes G8–G13), G15, G16, G18 | 9 | Hostile template, unauthorised call and audit-edit tests pass |
| 3 | Parser contract, browser and Recycle Bin, activity table, timeline | 10 | Planted records appear on the timeline with sources |
| 4 | Watchlists, bookmarks, leads, Leads page | 10 | Planted items appear as leads; decisions survive a rebuild |
| 5 | File type check, USB, UserAssist, RecentDocs, and their three lead rules | 7 | Planted registry activity is found |
| 6 | AI claim check and context budget | 5 | Invented identifiers are marked unverified |
| 7 | Installer, documentation, evaluation, demo rehearsal | 8 | Clean-machine install and a full demo succeed |
| | **Core total** | **57** | |
| Stretch | Event logs, ZIP and attachments, OCR | 12 | |

**If time is short:** phases 0, 1, 3 (browser only) and 4, plus G8. About 30 days. The demo then leaves out the AI claim mark, custody in the
report and the audit check, and installer and documentation time is still needed on top.

**Order:** 0 → 1 → 2 and 3 in parallel → 4 → 5 and 6 in parallel → 7.
The parser contract and new tables are agreed first, so people can work separately.

**Suggested ownership:** (1) worker and parsers, (2) data, services and security,
(3) UI, (4) tests, test image, evaluation, report and installer.

## 10. How each change is made

1. Branch from `gui-polish` per item (`fix/...`, `feat/...`).
2. Write a failing test, then the code.
3. Run the affected test files, then all files one at a time with a time limit, since a single
   full run can hang.
4. `ruff check` on changed files; `mypy app/` must not gain errors.
5. Review by a second person, then merge.
6. Update `README.md` and `AGENTS.md` when behaviour changes. Both are partly out of date today.

CI (`portable-quality.yml`) runs only a small set of test files. Widen it in phase 2.

## 11. Testing and evaluation

| Level | Covers |
|---|---|
| Unit | Each parser on small fixtures, including damaged ones; each lead rule; claim check |
| Integration | Worker on a demo image → import → analysis → search → report |
| Upgrade | An existing database opens with all data |
| Security | The tests named in phase 2 |
| UI | Existing offscreen Qt tests plus a manual checklist (`docs/GUI_VISUAL_QA.md`) |
| Live | Manual runs with real Ollama and Qdrant |

**Evaluation to report in the project** (measured against the answer key):

| Measure | Meaning |
|---|---|
| Parser recall and precision | Planted records found; false records produced |
| Leads: precision at 10 | Share of the top 10 leads that were planted items |
| Retrieval: hit at 5 | Right source in the top 5, over 20 fixed questions |
| Claim check | Planted false statements correctly marked |
| Time to first finding | With and without IDFA, same tasks |
| Examination time | Per image size, on this laptop |

## 12. Risks

| Risk | Response |
|---|---|
| Time runs out | Follow the short path in section 9; keep stretch items out until core is done |
| `phi3:mini` gives weak answers or is slow | Leads and parsers do not depend on it; measure; try `llama3.2:3b` |
| No realistic Windows test image | Start building it in phase 0 |
| Registry or event libraries fail on 3.12 | Check in phase 0; parser reports `unavailable` |
| Database upgrade loses data | Back up first; upgrade test |
| Team edits the same large files | Add new modules instead of growing pages over 2,000 lines |
| Overstating results in the viva | Say what is verified, what is assisted, and what is not supported |

## 13. Demo and viva

**Demo (about 8 minutes):** create a case → add the synthetic image and show matching hashes →
examine → open Leads → click a lead to its source → show the timeline around it → ask one
question and show a marked claim → accept the lead as a finding and verify it → generate the
report with hashes and custody → show the audit check.

**Be ready to answer**

| Question | Short answer |
|---|---|
| How do you know evidence was not changed? | Hashes at intake, verification, read-only access; the source is not hashed separately unless we add it |
| Can the AI invent evidence? | It can write false text; identifiers not found in sources are marked, and nothing is a finding until a person verifies it |
| Why local? | Case data stays on the machine; cloud is optional and needs consent |
| Is it court admissible? | No claim of that; it supports an investigator's work |
| How is this different from Autopsy? | Autopsy is far broader; IDFA focuses on explained leads and cited answers on a local model |

## 14. Still open

1. Submission and demo dates, and how many people will actually work on it.
2. Whether the college requires a particular document format or feature.
3. Approval of the recommendations in section 6.
