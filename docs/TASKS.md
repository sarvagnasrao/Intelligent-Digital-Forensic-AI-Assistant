# IDFA Task Breakdown

Canonical, machine-readable task state lives in `PROJECT_STATE.yaml` (tasks
section). This file is the human-readable index. Do not renumber or delete task
IDs; append new ones with a decision entry in `docs/DECISIONS.md`.

**Canonical task count: 55** (`P00-00` … `P12-03` in
`docs/MASTER_IMPLEMENTATION_PLAN.md` and `PROJECT_STATE.yaml`). `P00-05` appears
only as a documentation-phase label in `docs/TASKS.md`; it is not a registered
task and is not counted.

## Commit convention (implementation freeze)

- **Implementation commit**: `82e5771c5222a6254ea6b36c6f654efd263e9148` —
  production source changes of the final implementation sprint.
- **Prior state-reconciliation commit**: `0f5ded90e981945af7b120f9c19ab506053ac0f5`
  — PROJECT_STATE head update only.
- **Current release HEAD**: `PROJECT_STATE.yaml` records the audited
  implementation commit as `current.head`; the published SHA of the
  freeze-preparation state commit is reported in the final handoff and verified
  with `git rev-parse` locally and on `origin/release/idfa-desktop`.

Statuses below are **implementation** statuses from source inspection only.
Verification remains unauthorized (`testing_authorized: false`), so no task is
marked accepted from code presence alone.

## Implementation reporting protocol
All task implementation reports MUST follow `AGENTS_STRICT_REPORTING.md`. For each
completed task: report task ID, actual Git diff file list, exact functions/classes
changed, before/after behavior, one status (IMPLEMENTED / PARTIALLY IMPLEMENTED /
BLOCKED / NOT IMPLEMENTED), integration coverage and outstanding work. Maintain
`implementation_status` and `verification_status` separately in PROJECT_STATE.yaml;
`testing_authorized` remains false.

## Phase 00 — Project consolidation
- P00-00 Initial implementation audit — DONE (historical evidence).
- P00-01 Reconcile checkout and canonical ledger — DONE; head reconciled each sprint.
- P00-02 Reproducible Python runtime — DONE (documented).
- P00-03 Diagnose full-suite stall — DONE (historical).
- P00-04 Quality gates and CI — DONE (historical); no CI triggered in this sprint.

## Phase 01 — Forensic foundation
P01-01 … P01-08 — implemented: worker HMAC/auth, registered-path authorization,
DPAPI secrets and consent, independent copy hashing, safe backup/restore,
service-boundary authorization, AI context containment and auth lifecycle.
Verification pending.

## Phase 02 — High-performance ingestion
P02-01 case lifecycle — implemented. P02-02 bulk intake — implemented.
P02-03 image readers — partially implemented (RAW/segmented/EWF code present;
fixture proof blocked by missing EWF/fs fixtures). P02-04 examination queue,
coverage and recovery — implemented (persisted jobs, cancel/pause/resume,
progress counts). P02-05 deleted-file examination — implemented for metadata;
carving out of scope.

## Phase 03 — Artifact extraction
P03-01 text/PDF/Office/contacts — implemented with real parsers. P03-02
structured browser/SQLite/Registry/EVTX — partially implemented (real parsers
in `worker/extended_extraction.py`; EVTX/Registry require optional packages).
P03-03 email/attachments — implemented (EML/MBOX/vCard/RTF/MSG-lite boundaries).
P03-04 image metadata and OCR — partially implemented (EXIF via stdlib; OCR
requires Tesseract binary). P03-05 audio/video metadata and transcription —
partially implemented (container/ID3 metadata; transcription requires local model).

## Phase 04 — Search and indexing
P04-01 FTS5 reliability — implemented (safe syntax, degraded/error states).
P04-02 embeddings/index lifecycle and hybrid retrieval — implemented
(content-addressed cache, deterministic IDs, RRF k=60, case isolation).
P04-03 retrieval benchmark — blocked by owner ban on benchmarks.

## Phase 05 — AI engine
P05-01 grounded context and citation validation — implemented (bounded budget,
literal citation checks and claim-support warning in the worker).
P05-02 model lifecycle/workflow — implemented (provider routing, fail-closed
consent, no silent fallback). P05-03 accuracy/refusal evaluation — blocked by
owner ban on evaluations.

## Phase 06 — Investigation intelligence
P06-01 entity extraction/normalization — implemented (deterministic extraction,
normalizer, alias normalization for memory). P06-02 knowledge graph — implemented
(normalized `RelationshipSupport`, indexed neighbourhood, incremental support
reconciliation, interactive graph). P06-03 timeline — implemented (bounded,
provenance-preserving events).

## Phase 07 — Advanced capabilities
P07-01 anomaly — implemented (deterministic rules, entropy, non-destructive
observation lifecycle). P07-02 credentials — implemented (masked indicators).
P07-03 watchlists — implemented (case-scoped CRUD, deterministic matching).
P07-04 contradictions — implemented (non-destructive, normalized grouping,
bounded candidate processing, investigator review). P07-05 offline Geo Map —
implemented (EXIF GPS, IP geo, exact/approximate distinction, local assets);
GeoIP database and map images are owner-supplied. P07-06 comparison/briefing —
implemented.

## Phase 08 — Investigator interface
P08-01 notes and finding lifecycle — implemented. P08-02 reports — implemented
(evidence-linked, hash manifest). P08-03 audit/custody — implemented (hash chain
verification now reachable from both audit pages). P08-04 case bundles —
implemented (versioned, SHA-256, duplicate-safe, transactional import).
P08-05 tamper evidence — implemented (audit chain and report hash verification).

## Phase 09 — Optimization
P09-01 benchmark — blocked by owner ban. P09-02 bounded memory/concurrency —
implemented (streaming, bounded caches, per-provider pacing, cross-process
reservations). P09-03 hardware/storage monitoring — implemented (truthful
capability probes).

## Phase 10 — GUI acceptance
P10-01 thread lifecycle — implemented. P10-02 navigation — implemented
(case-centric, all workflows reachable). P10-03 native visual/DPI acceptance —
blocked pending owner-authorized runtime review.

## Phase 11 — Deployment
P11-01 setup/launcher/shutdown — implemented (scripts present, no launch in
this sprint). P11-02 local prerequisites/assets — partially implemented; model
and map assets require owner authorization to download. P11-03 clean install /
upgrade acceptance — blocked pending owner runtime review.

## Phase 12 — Release
P12-01 GUI-driven demonstration — blocked pending owner runtime review.
P12-02 final review — blocked pending verification authorization.
P12-03 documentation — implemented against the reviewed source.

## Phase 01 task IDs and dependencies (required)

| Task | Title | Depends on |
|---|---|---|
| P01-01 | Authenticate local worker | P00-01, P00-02 |
| P01-02 | Registered-evidence authorization | P01-01 |
| P01-03 | Protect provider secrets and enforce consent | P01-01 |
| P01-04 | Independent evidence copy integrity | P01-02 |
| P01-05 | Safe database backup and restore | P00-02 |
| P01-06 | Enforce authorization at service boundaries | P01-01 |
| P01-07 | Contain unsafe AI context and unsupported answers | P01-01 |
| P01-08 | Authentication lifecycle and privacy baseline | P01-06 |
