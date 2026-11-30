# IDFA — Master Implementation Plan

**Plan ID:** IDFA-MASTER-001 · **Revision:** 1.2 · **Baseline audit:** 27 November 2026

**Canonical repository location:** `docs/MASTER_IMPLEMENTATION_PLAN.md`  
**Live status:** `PROJECT_STATE.yaml`  
**Scope:** Restored Python/PySide6 Windows desktop IDFA; not the abandoned Electron rewrite.

## 1. Objective and source of truth

Complete a local-first, evidence-preserving, AI-assisted investigation workstation: case → registered evidence → integrity → examination → extraction/index → search/correlation → grounded AI → investigator review → report → custody/audit. Keep the current architecture and reuse verified implementation. AI proposes; investigators verify. Do not equate a model answer, anomaly, co-occurrence or geolocation estimate with proof.

### Source hierarchy

- `PROJECT_IMPLEMENTATION_AUDIT.md` (27 Nov 2026), especially §§2, 4–12, 15: historical implementation and executed-test evidence.
- `PROJECT_COMPLETION_BACKLOG.md`: original repair IDs, priorities and acceptance criteria; retained as historical source, mapped to permanent phase/task IDs below.
- `IDFAA_Detailed_Project_Summary.pdf`, §§4–7, 11–19, 30–31: original objectives and 22 FRs; historical React architecture and implementation claims are not current desktop evidence.
- `docs/PROJECT_COMPLETION_PLAN.md` and `docs/GUI_VISUAL_QA.md` in the selected repository: existing engineering and native QA guidance.
- Actual current source, reproducible tests and user-approved scope decisions take precedence over historical claims. The shared conversation links have not been inspected; no requirements are inferred from them.

## 2. Baseline and scope decisions

- Repository: https://github.com/sarvagnasrao/Intelligent-Digital-Forensic-AI-Assistant
- Audited branch: `improvement/gui-polish`; HEAD `9ff5fb9f5123fa77fce7980684097f90c2db75ae`. This is a historical baseline, not a claim about today’s HEAD.
- Audit observed local edits to AI, config, findings, reports and worker code and untracked evaluation/fixture/runtime folders. Preserve them. It also reported `newww` as an unreviewed remote branch; no switch or merge is authorized.
- Architecture: PySide6, FastAPI worker, SQLite/SQLAlchemy/Alembic, pytsk3/pyewf, Qdrant, Ollama, ReportLab. Existing SQLite relationship store is retained. Model selection is configurable; phi3:mini/all-minilm were the audited models, not a mandate to change them.
- Primary target is Windows. Core processing and inference offline; optional cloud disabled by default and consent-gated. Physical-device acquisition, decryption, general-purpose carving, advanced multimodal analysis, distributed processing and cross-platform deployment are not silently promised.
- All 22 original FRs remain core. Promote anomaly/entropy, credential review, watchlists, contradiction detection and offline Geo Map from optional backlog to required scope; Geo Map follows the previously established project requirement. Plan also includes OCR, transcription, structured artifact coverage and remaining document/email formats. Exact supported variants depend on fixture validation and documented decisions.
- Planning decisions: elevate unsafe live DB restore and authorization bypass to P0; split SEC-01 into authentication and path authorization; contain AI context/refusal P0 early, finish evaluation later. Treat tamper-evident audit/report hashes as planned hardening; digital signatures, TOTP (not a named FR), public self-registration, advanced carving and other research require explicit scope decisions. Do not remove requirements without user approval.

## 3. Already implemented and verified baseline

| Area | Retain / evidence of progress | Remaining limitation |
|---|---|---|
| Foundation | Desktop shell, worker health, SQLite, archive migration; compileall passed | Split environments, full suite stall, unsafe restore, installer assets absent |
| Cases/auth | First-run admin, PBKDF2, roles, case CRUD/archive/restore | Narrow checks, service-level access and session lifecycle |
| Evidence/exam | Single intake, SHA-256/MD5, text examination, progress/cancel/pause, recovery | Independent copy hash, bulk intake, image/filesystem validation, deleted-content limits |
| Extraction | Common text, text PDF, modern Office, RTF, EML/MBOX/vCard, Deep SQLite | Structured artifacts, MSG/attachments, OCR/EXIF, media, unsupported variants |
| Retrieval | FTS5/BM25, filters, regex, Qdrant embeddings, RRF k=60, deterministic IDs | FTS syntax, semantic errors, default-settings benchmark |
| AI | Genuine local Ollama generation, source blocks, case chat history | Context mismatch, relevance/refusal, claim support, consent/cancel |
| Intelligence | Deterministic entities, reviewed relationships, file MAC timeline | Model NER, graph canvas, content events, advanced intelligence |
| Findings/report/audit | Synthetic finding create/verify, PDF generation, records persisted | GUI save, notes, access, report consistency, missing audit events |
| GUI/deployment | 21 routes reported; 15 offscreen tests passed; launch scripts exist | Native visual QA, broken actions, thread shutdown, offline install |

**Executed evidence from audit:** 41 portable tests passed; 15 offscreen tests passed; compileall exit 0. Full suite stopped after a failure and separately stalled at 17%; 1496 Ruff findings. These are not a passing release gate. The service-level one-text-file workflow persisted after restart; local AI was NOT run in that isolated workflow and analysis was only enqueued. No full GUI disk-image acceptance or PDF-content inspection was demonstrated. Saved hybrid recall@20 was 30/30 under non-default settings, with FTS retries; no validated claim-level answer accuracy.

## 4. Original requirement traceability (immutable baseline)

The statuses below reproduce audit §5, not the inconsistent narrative in §15. V = narrow verified, U = implemented-unverified, P = partial, M = missing. 3 V + 10 U + 6 P + 3 M = 22; 19/22 have some implementation. Do not interpret 3/22 as full acceptance or 19/22 as completion. Live acceptance is recorded in PROJECT_STATE.yaml.

| FR | Requirement | Audit status | Evidence/gap | Closing task IDs |
|---|---|---|---|---|
| FR-01 | User registration and authentication | Implemented — unverified | First-run admin and PBKDF2; full auth lifecycle unverified. | P01-08 |
| FR-02 | Role-based user management | Verified (narrow) | Narrow role checks; service/admin bypass gaps. | P01-06, P01-08 |
| FR-03 | Investigation case management | Implemented — unverified | CRUD/archive present; actor check gap. | P02-01 |
| FR-04 | Multiple evidence file uploads | Implemented — unverified | Single intake verified; bulk blocked. | P02-02 |
| FR-05 | Evidence integrity verification | Verified (narrow) | SHA-256/MD5 narrow checks; independent copy missing. | P01-04, P02-02 |
| FR-06 | Automated text and metadata extraction | Implemented — unverified | Many extractors; structured/media gaps. | P03-01, P03-02, P03-03, P03-04, P03-05 |
| FR-07 | Evidence indexing and retrieval | Verified (narrow) | FTS5/Qdrant/RRF narrow verification; syntax/errors. | P04-01, P04-02, P04-03 |
| FR-08 | Natural-language AI investigation | Partial | Local generation; relevance/context/grounding gaps. | P01-07, P05-01, P05-02, P05-03 |
| FR-09 | Evidence citations and query history | Implemented — unverified | Source blocks/history; citation support unverified. | P05-01, P05-02, P05-03 |
| FR-10 | Automated entity identification | Implemented — unverified | Deterministic extraction; model NER unmeasured. | P06-01 |
| FR-11 | Entity relationship visualization | Implemented — unverified | Relationship table; interactive graph missing. | P06-02 |
| FR-12 | Timeline reconstruction | Implemented — unverified | File MAC events; content events missing. | P06-03 |
| FR-13 | Anomaly detection | Missing | Missing. | P07-01 |
| FR-14 | Credential discovery and review | Missing | Missing. | P07-02 |
| FR-15 | Keyword monitoring | Missing | Missing. | P07-03 |
| FR-16 | Investigation notes | Partial | Finding/artifact notes only. | P08-01 |
| FR-17 | Contradiction detection | Partial | Manual labels; automated detector missing. | P07-04 |
| FR-18 | Forensic report generation | Implemented — unverified | PDF service test; content and access gaps. | P08-02 |
| FR-19 | Audit trail management | Implemented — unverified | Records/export; event gaps and no tamper evidence. | P08-03, P08-05 |
| FR-20 | Hardware and storage monitoring | Partial | One-shot info; continuous monitoring missing. | P09-03 |
| FR-21 | Case import and export | Partial | Export only. | P08-04 |
| FR-22 | Background evidence processing | Partial | Examination queue/recovery; processing persistence gaps. | P02-04, P09-02 |

**Mandatory additional acceptance areas:** offline Geo Map (P07-05); forensic format/coverage (P02/P03); privacy, authorization, evidence integrity and safe recovery (P01); performance (P09); usability/accessibility (P10); Windows offline installation (P11); traceability, maintainability and reproducibility (P00/P08/P12). Cross-platform portability is assessed separately, not claimed as delivered.

## 5. Permanent phases and task register

Task IDs are immutable. All implementation tasks below start PLANNED unless the live ledger records verified evidence; P00-00 is DONE only for delivery of the audit, and P00-01 is the next reconciliation task. P0 = critical security/integrity/data-loss/safety; P1 = core acceptance; P2 = quality/hardening. Dependencies are prerequisites, not estimates. Resolve baseline/environment blockers first, then prioritize P0. Independent tasks may run earlier when prerequisites are met, with a recorded reason; phase numbers remain fixed. A task can be split by adding a suffix (e.g. P03-02a), never renumbered or reused.

### Phase 00 — Baseline, project structure and test environment

Preserve and reconcile the audited checkout; establish repeatable, isolated verification.

**Exit gate:** The working tree and current HEAD are recorded; the test environment is reproducible; known baseline failures are reproducible and bounded. A failed historical full suite is not represented as passing.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P00-00 / P1 | Initial implementation audit | Audit documents delivered (27 Nov 2026). Verification remains incomplete. | — | Retain the two original audit documents as historical evidence; do not mark their audited features complete merely because the audit exists. | Audit §§1–15; backlog |
| P00-01 / P0 | Reconcile checkout and establish the canonical ledger | Audited HEAD 9ff5fb9; local modifications and untracked evaluation files; subsequent changes unknown. | P00-00 | Record current branch, full SHA, remote refs, diff and untracked files without exposing secrets; preserve local work; reconcile any post-audit fixes using evidence; install this plan and state; record active task and exact next action. Do not switch to the unreviewed newww branch. | Audit §2; new planning control |
| P00-02 / P1 | Reproducible Python runtime and test environment | System Python and .venv have different dependencies. | P00-01 | Document supported Python/native dependency versions and runtime/test commands; isolated config/data/Qdrant namespace; test collection and native dependency probes repeatable; no real-case access. | Audit §7.1; QUALITY-01 |
| P00-03 / P1 | Diagnose full-suite stall and existing regression | 41 portable + 15 offscreen passed; full suite fails/stalls; _apply_clean_ui regression. | P00-02 | Reproduce failure on appropriate baseline; repair test/production contract as warranted; identify hanging test/process and bounded teardown; collect full suite with explicit outcomes. Do not mask failures or delete tests; record any remaining blocker. | QUALITY-01; Audit §7.3 |
| P00-04 / P1 | Quality gates and CI | Compilation passes; 1496 Ruff findings; limited CI. | P00-02, P00-03 | Windows full suite and native tests, portable subset, lint/type checks and retained artifacts; branch triggers appropriate; triage real undefined names first, establish explicit lint debt baseline and no-new-debt gate. Do not mass-format unrelated files. | QUALITY-01; Audit §7 |

### Phase 01 — Security and evidence integrity

Close critical trust-boundary, data-loss and AI safety exposures before expanding functionality.

**Exit gate:** Sensitive worker routes and source paths are authorized, cloud secrets and consent are protected, copies independently verified, restore safe, service access enforced, and unsafe AI paths contained. No open P0 may be bypassed to release a feature.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P01-01 / P0 | Authenticate local worker (SEC-01A) | Unauthenticated worker; per-launch auth repair not confirmed. | P00-01, P00-02 | Inventory all callers/routes; random per-launch credential, loopback-only binding, no secrets in argv/logs/plaintext config; reject missing/invalid auth on all sensitive routes; minimal public health; reject unrelated worker/occupied port; restart/rotation tests. | SEC-01; Audit §9.1(1) |
| P01-02 / P0 | Registered-evidence authorization (SEC-01B) | Caller-supplied image paths accepted. | P01-01 | Authorize active-case registered evidence/job IDs at trusted service boundary; validate canonical paths and segment sets, reference-based evidence, symlinks/reparse points and archive/removal; reject arbitrary paths and cross-case requests; test direct API bypass and source substitution. | SEC-01; Audit §9.1(1) |
| P01-03 / P0 | Protect provider secrets and enforce consent | DPAPI storage exists; decrypted keys in HTTP body; worker consent gap. | P01-01 | Keep plaintext keys out of HTTP request bodies and logs; select documented secure provider boundary; local-only default; enforce case-scoped consent at trusted egress boundary and revocation; fake provider tests; no arbitrary provider endpoint from untrusted caller. | SEC-02; AI-02; Audit §§9–10 |
| P01-04 / P0 | Independent evidence copy integrity | Stored-copy hash only; reference hash checks exist. | P01-02 | Stream source and independently hash destination, compare before successful registration; detect source changes and segment mismatch; preserve historical verification, record failure and custody, clean only owned temporary/new failed copies; never alter original. | INTEG-01; Audit §9.1(3) |
| P01-05 / P0 | Safe database backup and restore | Restore overwrites live SQLite with open sessions. | P00-02 | Disable unsafe restore until safe implementation; validate backup and canonical target; quiesce workers/sessions, consistent SQLite backup incl. WAL handling, rollback/recovery on failure, preserve evidence linkage; test interrupted restore and reopen. | Audit §10(6); elevated from P2 |
| P01-06 / P0 | Enforce authorization at service boundaries | Actorless case/read/admin/report paths; GUI-only safeguards. | P01-01 | Require authenticated active actor and case access for sensitive reads/writes; enforce roles, last-admin/self-demotion, archive and read-only constraints; deny cross-case and direct-service bypass; test reports, findings, devices, search and exports. | AUTH-01; REPORT-01; Audit §9.1(6) |
| P01-07 / P0 | Contain unsafe AI context and unsupported answers | Context mismatch; no relevance gate; saved refusal metrics inconsistent. | P01-01 | Share worker context budget; deterministic pre-generation relevance/availability gate with explicit uncertainty; prevent normal oversized requests and refuse insufficient evidence; distinguish retrieval failure; keep AI feature limited until P05 evaluation; test full capacity and saved unanswerable cases. | AI-00; AI-01; Audit §§4.1,9.1 |
| P01-08 / P1 | Authentication lifecycle and privacy baseline | PBKDF2 600k and first-run admin exist; no self-registration/TOTP/lockout; inert session controls. | P01-06 | Verify first-run unique admin, legacy credential migration, password change, rate/lockout policy and logout/session behavior; authorized account provisioning instead of public self-signup unless approved; remove misleading controls/dead JWT or implement actual contract; document threat model and local/cloud privacy. | FR-01/02; AUTH-01; audit §§5,9,10 |

### Phase 02 — Case, evidence and examination reliability

Finish the reliable evidence lifecycle, including actual image examination.

**Exit gate:** Synthetic case lifecycle and registered image formats pass repeatable tests; interruption, cancellation, missing evidence and archival do not lose data or overstate coverage.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P02-01 / P1 | Complete case lifecycle and archive behavior | CRUD/archive/restore present; incomplete authorization and workflow verification. | P01-06 | Test create/edit/search/filter/assignment/status/priority/archive/restore, persistence and archived-case mutation denial across all services; no destructive ordinary case deletion. | FR-03; DATA-01 (case archive already exists) |
| P02-02 / P1 | Complete bulk intake and evidence lifecycle | Single-file intake verified; bulk/folder intake blocked. | P01-04, P01-06, P02-01 | Support safe multi-file/segment grouping, duplicate handling, reference and managed copies, remove/restore, missing/modified state, explicit partial results and per-item audit; never group unrelated files or overwrite evidence. | FR-04/05; Audit §§5,12 |
| P02-03 / P1 | Validate image readers and filesystem matrix | RAW/FAT limited evidence; EWF, split boundaries and other filesystems unverified; suffix gaps. | P01-02, P02-02 | Fixture-driven RAW/DD, segmented RAW and EWF sets incl. later segments; MBR/GPT, FAT, NTFS, exFAT, ext2/3/4 as supported by native readers; record actual parser results, segment order, offsets, missing/corrupt/encrypted cases; unsupported combinations explicit. Test acquired HDD/SSD/mobile-storage images, not physical acquisition. | EXAM-01; Audit §6 |
| P02-04 / P1 | Examination queue, coverage and recovery | Progress/cancel/pause and examination recovery present; processing service in-memory; serialized worker targeted tests passed. | P02-03 | Persist job lifecycle where needed, safe cancellation/pause/resume/retry/restart, concurrent examination isolation, idempotent results, explicit eligible/processed/failed/skipped/unknown counts; test interrupted worker and duplicate dispatch. | FR-22; CON-01; Audit §§5,8 |
| P02-05 / P1 | Deleted-file examination and honest recovery scope | Deleted-file metadata only; recovered wording misleading; no carving. | P02-03, P02-04 | Validate allocated/deleted metadata and recoverable content where supported; do not follow unsafe links or imply overwritten content recovered; source offsets/limitations retained. General-purpose carving remains separately scoped research unless approved. | Audit §6; original evidence scope |

### Phase 03 — Artifact extraction and format coverage

Complete the agreed extraction capabilities and document actual format limits.

**Exit gate:** Each supported format has a fixture, expected output, provenance and failure/partial-state tests. Unsupported or encrypted material is explicitly disclosed.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P03-01 / P1 | Validate existing text, PDF, Office and contact extractors | TXT/LOG/CSV/JSON/XML/HTML, text PDF, modern Office, RTF, EML/MBOX/vCard implemented with limitations. | P02-04 | Known-output fixtures for encodings, malformed documents, supplementary text, formula/hyperlink handling, encrypted/image-only PDF and partial extraction; preserve original file, source locator and coverage; no active content execution. | FR-06; Audit §6 |
| P03-02 / P1 | Structured browser, SQLite, registry and event artifacts | Generic SQLite Deep profile; browser heuristic; .reg broken; no EVTX parser. | P03-01 | Read-only structured browser visit records, SQLite row provenance and WAL policy, registry .reg/hive and supported event log records; normalize timestamps with original values; test corrupt/unsupported and missing sidecars; no silent generic-text-as-structured claims. | Audit §6; backlog P3 format gaps |
| P03-03 / P1 | Email, attachments and remaining document formats | EML/MBOX text; MSG/attachments and legacy Office absent. | P03-01 | Implement or validate MSG, message/attachment provenance, bounded nested extraction, supported legacy Office via safe local parsers; distinguish attachment metadata from actual content; disclose unsupported variants, no macro execution. | Audit §6; backlog P3 format gaps |
| P03-04 / P1 | Image metadata and OCR | Image metadata inventory only; no EXIF/OCR. | P03-01 | Offline EXIF/GPS and OCR for supported images/scanned PDF; page/region citations, language/model and confidence/limitations; bounded processing, malformed input and missing model tests. | FR-06; PDF §§5,30; backlog P3 |
| P03-05 / P1 | Audio/video metadata and transcription | Audio/video registered; no transcription/container metadata. | P03-01 | Local supported container metadata and speech transcription (video audio track where applicable); timestamped provenance, resource limits, cancel and unsupported-codec/missing-model states; no claim of full visual understanding. | FR-06; PDF §§5,30; backlog P3 |

### Phase 04 — Search, indexing and retrieval

Make deterministic and semantic search reliable, scoped, reproducible and measurable.

**Exit gate:** All search modes distinguish no match from failure, preserve provenance, respect case/evidence state, and pass default-configuration retrieval evaluation.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P04-01 / P1 | Repair FTS query syntax and search failure reporting | FTS5 BM25 and regex work narrowly; natural-language and syntax bug; semantic exceptions become []. | P01-06, P03-01 | Safe natural-language/explicit syntax separation; exact, phrase, regex and date/evidence filters; structured degraded/error states; case/removed/archived scope and source navigation tests; disclose regex scan cap. | SEARCH-01; Audit §4.1 |
| P04-02 / P1 | Reliable embeddings, index lifecycle and hybrid retrieval | Real all-minilm, deterministic IDs, Qdrant RRF k=60; settings drift and event-loop inconsistency. | P04-01 | Validate default chunking and model version, deterministic points, stale cleanup, re-index counts, case isolation, failed/partial index states and restart; eliminate or correct unused worker /search contract; no source occurrence loss during dedup. | FR-07; INDEX-01; Audit §4.1 |
| P04-03 / P1 | Reproducible retrieval benchmark | Saved R@20 30/30 hybrid, non-default chunking and retried FTS errors. | P04-02 | Freeze synthetic query set and relevance labels; compare keyword/semantic/hybrid on 1200/200 default vs 6000/200 separately; report recall@k, MRR, latency, errors and negative/cross-case cases; retain raw results and configs; no answer-accuracy claim. | INDEX-01; Audit §11 |

### Phase 05 — AI investigation and answer accuracy

Make case-grounded AI useful without treating generated claims as facts.

**Exit gate:** The actual application path passes context, refusal, citation, privacy, cancellation and independent claim-support checks; benchmark limitations are disclosed.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P05-01 / P1 | Grounded context, citation and claim support | Real Ollama; citation marker validation only; missing sources; context/refusal defects. | P01-07, P04-02 | Use actual worker prompt path, bounded context/history, evidence delimiters and untrusted-text isolation; source IDs/excerpts verified against retrieved artifacts; flag unsupported claims and abstain on insufficient evidence; preserve query history and provenance. | AI-00; AI-01; AI-02; FR-08/09 |
| P05-02 / P1 | AI model lifecycle, errors and investigator workflow | Local model works; sync HTTP cancellation limited; cloud/save controls hidden. | P01-03, P05-01 | Model availability/config selection, cancellation with truthful state, timeout/retry, consent/revocation UI, local-only operation, source navigation and proposed finding action; distinguish model failure from no evidence; never auto-approve AI findings. | Audit §4.1; GUI-01; FR-08/09 |
| P05-03 / P1 | End-to-end AI accuracy and refusal evaluation | Direct-Ollama run not actual worker path; timeout; empty judging sheets. | P05-02, P04-03 | Run actual GUI/service/worker path on fixed answerable/unanswerable/adversarial synthetic questions; independent claim labels, citation correctness/coverage, refusal quality, latency/timeouts and settings; publish raw artifacts and agreed acceptance thresholds before judging; no invented scores. | INDEX-01; AI-01/02; Audit §11 |

### Phase 06 — Entities, knowledge graph and timeline

Provide traceable entity, relationship and event analysis.

**Exit gate:** Entity/relationship counts survive re-indexing, every graph edge and event has inspectable provenance, and ambiguous identities/timestamps remain explicit.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P06-01 / P1 | Entity extraction, normalization and identity review | Deterministic extraction verified narrowly; model NER unverified. | P03-01, P04-02 | Test identifier formats, entity frequency per evidence, alias/identity uncertainty, dedup/re-index and literal source spans; measure model-assisted NER precision/recall on labeled synthetic data; deterministic methods for structured IDs. | FR-10; Audit §4.1 |
| P06-02 / P1 | Evidence-backed interactive knowledge graph | Reviewable SQLite relationships; no node-edge view. | P06-01 | Retain existing relationship store; implement zoom/pan/filter/selection, sparse typed links and source drill-down; separate observed/inferred/reviewed relationships; test re-index, ambiguous identity, duplicate edges and large graph responsiveness. No mandatory new graph database. | UI-01; FR-11; Audit §§4.1,12 |
| P06-03 / P1 | Complete timeline and event correlation | File MAC timestamps only. | P03-02, P06-01 | Add supported content/browser/email/log events with raw timestamps, timezone and uncertainty; filter, sort, cross-source inspection and provenance; no causation claim from temporal proximity. | FR-12; Audit §§4.1,5 |

### Phase 07 — Advanced forensic intelligence

Complete the missing original intelligence requirements and offline geographic analysis.

**Exit gate:** Anomaly, credential, watchlist, contradiction and geographic features operate on authorized case evidence, with source references, uncertainty and investigator review.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P07-01 / P1 | Anomaly detection and entropy analysis | Missing. | P03-01, P06-03 | Deterministic entropy and timestamp anomaly rules, explicit thresholds and source evidence; distinguish compressed/encrypted from suspicious; test normal/anomalous/unknown cases; review workflow and no guilt inference. | FR-13; PDF §13; backlog P3 promoted |
| P07-02 / P1 | Credential discovery and review | Missing. | P03-01, P01-06 | Authorized local scanning for supported credential indicators, masked display/export/logging, access-controlled reveal, source reference and false-positive review; synthetic-only tests; no external validation or use of discovered credentials. | FR-14; backlog P3 promoted |
| P07-03 / P1 | Case keyword watchlists | Missing. | P04-02 | Case-scoped watchlist CRUD, deterministic matching, source hits and counts; re-index idempotency, permissions and audit; explicit matching semantics. | FR-15; backlog P3 promoted |
| P07-04 / P1 | Evidence-backed contradiction detection | Manual supports/contradicts labels only. | P05-01, P06-01, P06-03 | Detect candidate conflicts using normalized facts/events and optional grounded AI; show both sources, context/time ambiguity and confidence; investigator confirm/reject; test genuine conflicts vs different dates/subjects; no automatic factual verdict. | FR-17; backlog P3 promoted |
| P07-05 / P1 | Offline Geo Map and geographic evidence | No map, EXIF or IP geolocation. | P03-04, P06-01 | Local licensed geolocation database and local map assets, EXIF coordinate provenance, approximate IP region and database date; handle private/reserved/unmapped IPs; no network calls or precise-person-location claims; offline tests. | Prior required Geo Map; PDF §§30–31; backlog P3 promoted |
| P07-06 / P2 | Artifact comparison and entity/case briefing | Duplicate-content edges; deterministic briefing helper unverified. | P06-01, P04-02 | Side-by-side supported text/metadata comparison and source-linked entity/case briefings; clearly label generated interpretation and differences; test missing/removed sources. | Audit §4.1 |

### Phase 08 — Findings, reports and audit accountability

Complete the investigator verification and reporting chain.

**Exit gate:** Authorized findings, notes, custody and reports are consistent with evidence state, persist across restart, and record the responsible actor and supporting sources.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P08-01 / P1 | Investigation notes and finding lifecycle | Finding create/verify service tested; standalone notes absent; save-finding hidden. | P01-06, P05-02 | Case notes with author/time, proposed/manual findings, evidence links, review/approve/reject/re-review, append-only status history; permission tests and reachable GUI action; no AI auto-verification. | DATA-01; GUI-01; FR-16 |
| P08-02 / P1 | Consistent evidence removal, findings and reports | PDF generated in service test; removed-evidence inconsistency; content unverified. | P02-02, P08-01 | Guard generate/delete/export by actor/case; consistent removed/archived/missing source policy, re-review affected findings; report templates, source IDs, coverage/limitations, PDF content checks and version history. | REPORT-01; FR-18 |
| P08-03 / P1 | Complete audit and custody event coverage | Event models and UI; helpers unwired; no tamper evidence. | P01-06, P08-01, P08-02 | Record login/logout, case/evidence/verification/examination/search/AI/consent/findings/report/export actions with actor, time, case, result; distinguish technical events from human custody transfers; append-only normal operations, scoped export and explicit cap/pagination; test atomic event recording and failures. | AUDIT-01; FR-19 |
| P08-04 / P1 | Case bundle import/export and safe migrations | JSON/CSV export; no import. | P02-01, P08-02, P08-03 | Versioned validated case bundle and manifest, authorization, hash checks, traversal protection, conflict handling, transactional import, source/custody/report preservation, backup and migration tests; no overwriting unrelated cases. | DATA-01; FR-21 |
| P08-05 / P2 | Tamper-evident audit and report integrity | No hash chain/signature. | P08-03, P08-04 | Document threat model; add verifiable audit integrity and report hash manifest as appropriate; test modification detection, verification and limitations. Digital signatures and independent key custody require separate approved design; no tamper-proof/legal-admissibility claim. | PDF §31; audit §9 |

### Phase 09 — Performance and resource efficiency

Measure and optimize the actual bottlenecks without reducing forensic coverage silently.

**Exit gate:** Repeatable benchmark results include hardware, configuration, throughput, latency, memory, coverage and correctness before/after changes.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P09-01 / P1 | Forensic performance baseline | Retrieval timing only; no hash/scan/RAM baseline. | P02-04, P03-05, P04-03 | Measure synthetic small and large image/file sets, hash MB/s, extraction throughput, index time, peak memory, disk usage and UI latency; record hardware/model/settings/coverage; preserve raw logs. | PERF-01; Audit §11 |
| P09-02 / P1 | Bound memory and optimize bottlenecks | Large text/deleted scans need bounded buffers; resource usage unmeasured. | P09-01 | Streaming reads, bounded buffers/queues, batched persistence, safe caching and resource-aware scheduling; compare before/after against same fixtures; no silent caps or skipped evidence; cancellation/restart regression tests. | PERF-01; FR-22 |
| P09-03 / P1 | Hardware and storage monitoring | One-shot free-space/system info; no continuous monitoring/governor. | P09-01 | Accurate CPU/RAM/GPU/storage capability and free-space status, safe polling and resource limits, explicit unknowns; warn on insufficient space and avoid blocking UI; no fake hardware data. | FR-20; Audit §5 |

### Phase 10 — GUI and investigator usability

Complete the existing PySide6 interface, not a rewrite.

**Exit gate:** Every supported route and action passes functional and native visual checks; permission, loading, error, partial and empty states are truthful.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P10-01 / P1 | Repair existing GUI regressions and thread lifecycle | Artifact deletion self.nav crash; diagnostics QThread; hidden controls; read-only devices. | P00-03, P01-06 | Confirmed synthetic deletion authorized and safe, diagnostics tracked/cancellable and shutdown clean, read-only view allowed without writes, refresh errors visible; coordinate AI save/consent with P05-02 and P08-01; targeted Qt regressions. May be pulled forward for blocking tests. | GUI-01; Audit §10 |
| P10-02 / P1 | Consistent case-centric navigation and truthful states | 21 routes; offscreen subset passed; stale labels/inert controls. | P06-02, P06-03, P07-05, P08-04, P09-03, P10-01 | Retain PySide6 professional design; home case control center, case-scoped analysis; contextual actions, readable tables, provenance inspector, no dead controls/fake counts; fix reports/evidence refresh, audit truncation and misleading settings. | GUI-02; UI-01; docs/GUI_VISUAL_QA.md |
| P10-03 / P1 | Native Windows visual and accessibility acceptance | No native visual/DPI sign-off. | P10-02 | Run actual app at 1366x768, 1920x1080 and narrow window; 100–200% DPI, light/dark, keyboard, role-specific views, long text and empty/error/partial states; capture screenshots and inspect pixels with vision-capable reviewer; functional tests separately. | UI-01; docs/GUI_VISUAL_QA.md |

### Phase 11 — Installation and offline deployment

Deliver a reproducible, easy-to-launch Windows installation.

**Exit gate:** Fresh Windows setup, offline model/data bundle, launcher, safe shutdown, upgrade and uninstall are tested without modifying real evidence.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P11-01 / P1 | Reliable setup, one-click launcher and safe shutdown | Existing batch/PowerShell scripts; degraded health and dependencies not validated. | P00-02, P01-01, P10-01 | Resolve project directory automatically, check dependencies, start required local services, verify readiness, launch the PySide6 GUI, prevent conflicting duplicate instances, report startup failures clearly, save useful logs, shut down safely and never terminate unrelated processes. Double-clicking START_IDFA.bat (or shortcut) must open a usable app after one documented setup. | GUI-02; DIST-01; decision 008 |
| P11-02 / P1 | Local prerequisites, forensic libraries, models, OCR/transcription and offline map assets | packages/models absent; LFS/installer docs contradict. | P11-01, P03-04, P03-05, P07-05 | Availability and reproducibility of required local dependencies, native forensic libraries, AI models, OCR/transcription resources and offline map assets on the demonstration computer, with versions, hashes and a documented one-time setup. No installer or distributable bundle required. | DIST-01; GUI-02; decision 008 |
| P11-03 / P1 | Fresh checkout/profile setup, startup, recovery and data preservation | Not validated. | P11-02, P08-04, P10-03 | Verify setup from a fresh project checkout or isolated local environment, startup, restart, recovery and preservation of existing case data. No commercial upgrade/uninstall certification required. | DIST-01; decision 008 |

### Phase 12 — Final integration, evaluation and release

Prove the complete project against its fixed requirements and publish honest limitations.

**Exit gate:** All 22 FRs and mandatory extensions meet approved acceptance criteria; clean Windows GUI-driven synthetic workflow and full release gates pass; no unresolved P0/P1; limitations documented.

| ID / priority | Task | Audit baseline | Dependencies | Acceptance / evidence required | Original reference |
|---|---|---|---|---|---|
| P12-01 / P1 | Full GUI-driven college demonstration | Service-level text workflow succeeded; no full GUI disk-image run. | P00-04, P02-05, P03-02, P03-03, P05-03, P06-03, P07-01, P07-02, P07-03, P07-04, P07-05, P07-06, P08-05, P09-02, P10-03, P11-03 | On the demonstration computer with networking disabled after setup, complete the 25-step investigator workflow: one-click launch, authentication, case, disk/file evidence, independent hash, examination, extraction/index, exact/lexical/semantic/hybrid search, entities/graph/timeline/map, anomaly, credential, watchlist, contradiction, local AI with citations and refusal, reviewed finding, PDF report, audit/custody, case export/import, restart persistence and safe shutdown. Compare observed results with a coherent synthetic fixture. | Audit §§8,15; decision 008 |
| P12-02 / P1 | Final college requirements, security and evaluation review | No complete gate or claim-level accuracy proof. | P12-01 | Full suite with counts/skips, native QA, benchmark and security review; all 22 FRs and mandatory extensions traced to acceptance evidence; no open P0/P1; documented limitations; no professional certification claim. | FR-01–22; NFR; QUALITY-01; decision 008 |
| P12-03 / P1 | Accurate project documentation and demonstration instructions | Historical documents describe different architectures and stale results. | P12-02 | Deliver accurate project documentation, architecture descriptions, evaluation results and demonstration instructions matching the final reviewed SHA; exact launcher, one-time setup, synthetic fixture, expected results and recovery steps. Commercial release packaging is unnecessary. | DOC-01; decision 008 |

## 6. Execution and change-control protocol

### 6.1 Canonical files

| File | Purpose |
|---|---|
| `docs/MASTER_IMPLEMENTATION_PLAN.md` | Stable scope, phase IDs, task IDs, dependencies, acceptance criteria; change only by recorded decision |
| `PROJECT_STATE.yaml` | Single live status ledger; current HEAD, active task, task and FR states, blockers, next action, evidence references |
| `docs/verification/<TASK-ID>.md` | Per-task implementation and test evidence; command, result, configuration, fixture, commit and limitations |
| `docs/DECISIONS.md` | Append-only scope/architecture decisions, approved deferrals, priority changes |
| `docs/FILE_INDEX.md` or existing source map | Exact paths, interfaces, dependencies and tests; update changed modules only |
| Original audit/backlog | Immutable historical baseline; do not rewrite past failures as passes |

### 6.2 Task states

- PLANNED: defined, not started. READY: prerequisites met and selected. IN_PROGRESS: implementation or verification underway. BLOCKED: named prerequisite/failure prevents progress. REVIEW: implementation/test evidence awaiting review. DONE: acceptance criteria and required regression checks passed, evidence recorded, changes reviewed and committed. DEFERRED: explicitly approved scope decision with reason and impact.
- Baseline feature states (V/U/P/M) are not task states. Live FR acceptance begins UNACCEPTED; mark ACCEPTED only when all relevant closing tasks and FR-specific end-to-end criteria pass. Use PARTIAL/BLOCKED when supported. Do not promote from a historical code claim.
- Count progress separately: original FRs accepted / 22; mandatory extension acceptance; task states across the current register; phases with exit gates met. Show counts and denominators. Task counts are not effort-weighted or forensic accuracy.

### 6.3 Before and after every OpenCode task

1. Read AGENTS.md, this plan, PROJECT_STATE.yaml, relevant source and verification records. Reconcile actual HEAD and local changes. Select one READY task; mark IN_PROGRESS, record scope and dependencies. If no task is READY, resolve blockers rather than inventing a new roadmap.
2. Use relevant available skills and Graphify if installed/current. One lead, at most two independent writers with exclusive file ownership, read-only reviewer for security/forensic changes. No simulated delegation. Keep shared contracts and migrations coordinated.
3. Reproduce the defect or establish acceptance baseline. Implement smallest coherent change, run targeted tests then relevant broader regression checks. Preserve originals, use synthetic isolated data, avoid unauthorized cloud calls/large downloads. Never hide failures or skip tests to manufacture success.
4. Record actual commands, environment, collected/pass/fail/skip counts, exit codes, screenshots/logs, exact changed paths and remaining limits in verification record. Distinguish mock tests, native tests, real model calls and actual GUI workflows. Review security, integrity and migration changes independently.
5. Commit only isolated reviewed changes (no unrelated work, secrets, real evidence or runtime artifacts). Record full SHA, working-tree state, status, FR impact, next task and blockers in ledger. If acceptance fails, leave task BLOCKED or IN_PROGRESS. No automatic remote push/merge/force/reset; ask before remote changes.
6. Do not start dependent tasks until prerequisites are DONE. If a P0 requires immediate containment, document the decision and disable unsafe behavior until fixed; do not ship it as working. Update the existing phase, not a new master plan.

### 6.4 Verification record template

```markdown
# <TASK-ID> — <title>
Baseline branch/SHA:
Scope / acceptance criteria:
Source files changed:
Tests added or updated:
Commands, environment, exit codes and results:
Actual GUI/model/fixture evidence:
Security / integrity / migration review:
Known limitations and blockers:
Status and reviewed commit SHA:
FRs affected / next task:
```

### 6.5 Scope and release control

- A new requirement gets a new stable ID in the appropriate phase and an entry in DECISIONS.md. No deleting completed tasks or changing historical baseline. Explicit user approval is needed for architectural replacement, scope reduction, new paid/cloud services, destructive data actions or remote publication.
- Keep P2 tasks visible. A P2 deferral needs approval and must not undermine a core FR or release gate. Optional research is not counted as missing core functionality: multilingual expansion, advanced multimodal reasoning, YARA, STIX/TAXII, distributed/multi-investigator deployment, containerization, cross-platform packaging, general-purpose carving, cryptographic report signing and independent certification. TOTP/public self-registration policy and unsupported legacy variants must be explicitly decided, not silently promised.
- Final-year acceptance is not professional forensic certification. Professional deployment additionally requires independent forensic validation, security assessment, operational procedures, access/key management and jurisdiction-specific review.

## 7. Immediate next action

**P00-01 — Reconcile checkout and establish the canonical ledger.** This is a short setup/reconciliation task, not another comprehensive audit. If the previously prompted SEC-01A work has already been implemented, verify it and map it to P01-01; do not redo it. Otherwise complete P00-02 prerequisites and proceed to P01-01. Resolve P00-03/P00-04 alongside independent security tasks when safe. Prioritize P01-02 through P01-07 according to dependencies; no feature expansion while critical exposures remain uncontained.

## 8. Plan revision history

| Revision | Date | Change |
|---|---|---|
| 1.0 | 2026-11-27 | Consolidated original FRs, audit and backlog into permanent phases; added explicit dependencies, restore safety, scope decisions and verification ledger. |
| 1.1 | 2026-11-27 | Narrowed P11/P12 delivery acceptance to a prepared Windows demo laptop per decision D-2026-11-27-005; all FRs and mandatory extensions retained. |
| 1.2 | 2026-11-27 | Owner-approved college-project scope revision D-2026-11-27-008: no installer/distributable/enterprise/production packaging; full 22 FRs, mandatory extensions and complete GUI demonstration retained; P11/P12 criteria rewritten without changing task IDs. |
| 1.3 | 2026-11-30 | Source reconciliation only: 55 canonical task IDs confirmed (no renumbering); implementation statuses recorded separately from verification in PROJECT_STATE.yaml. No task ID or acceptance criterion changed. |
