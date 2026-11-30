# IDFA Changelog

## Bounded full-suite and retrieval evaluation (2026-11-30)

- Replaced the 1800-second full-suite run with 11 bounded groups; JUnit manifest
  accounts for all 1097 collected tests: 1071 PASS, 22 FAIL, 4 SKIP, 0 ERROR.
- Diagnosed all 22 failures: 11 already fixed in later source edits, 9 stale
  fixtures/expectations requiring separately authorized test changes, one
  missing local fixture and one launcher timeout with absent services.
- Retrieval evaluation completed with local all-minilm and isolated Qdrant:
  default 1200/200 hybrid R@20 28/30, MRR 0.8153, zero cross-case leakage,
  zero FTS syntax errors; labelled 6000/200 comparison also recorded.
- Corrected SearchService async client reuse across event loops (P04-03 defect)
  and lowered the AI lead marker to the expected truthful lowercase wording.

## Controlled verification and defect correction (2026-11-30)

- Isolated verification worktree and venv created from frozen baseline; scoped
  owner authorization recorded in PROJECT_STATE.yaml and docs/DECISIONS.md.
- Production DB backed up via SQLite backup (never modified); migrations 018
  and 019 corrected for SQLite and verified 009→027 plus fresh→027 with clean
  integrity/foreign-key checks.
- Confirmed and corrected production defects in consent service authorization,
  embedding session ownership, provider-budget identity/cancellation, worker
  HTTP error propagation, relationship ID iteration, Geo graticule API,
  navigation icon, Ollama shutdown hook, evidence intake signal contract and
  email/mbox attachment defaults.
- Consolidated affected-area regression: 170 passed, 1 warning, exit 0.
  Remaining failures are stale test fixtures or absent external services,
  documented in `docs/verification/VERIFICATION_2026-11-30.md`.

## Final consent integration and implementation freeze (2026-11-30)

- Migration 027 consent contract is authoritative for chat, evidence,
  embeddings and planning; legacy case flags are display-only and no longer
  accepted by any authorization decision.
- Desktop evidence selection (`authorized_selection`), cloud lead generation,
  embedding indexing/query and model-directed planning all use exact
  purpose-scoped consent; revocation is enforced immediately before provider
  transmission inside the provider lease.
- Worker `/analysis/cloud-passage` and `/generate` no longer use legacy consent
  or an unrestricted semaphore fallback; purpose checks run after lease
  acquisition and immediately before egress.
- Planning consent now uses the worker-route destination resolver shared by
  Settings and AI Analysis; one canonical provider-account budget covers chat,
  evidence, embeddings and planning.
- Implementation freeze recorded in PROJECT_STATE.yaml and docs/DECISIONS.md;
  55 canonical tasks reconciled, no P0 source defect remains open.

## Release-blocker closure (2026-11-30)

- Artifact deletion now batches every ID list in 400-parameter slices; no ID
  beyond the first 400 is excluded, and reviewed relationships/provenance survive.
- RelationshipSupport source FKs changed to ON DELETE CASCADE (model + migration
  026) so a deleted source cannot violate the single-source CHECK; support rows
  are active provenance while decisions and audit history remain.
- Purpose-scoped cloud consent service and table (migration 027) added for chat,
  evidence, embeddings and planning, with independent grants/revocations.
- One authoritative provider lease per outbound request; `with_lease()` cancels
  and awaits children before release; local cancellation is not claimed as remote
  termination.
- PROJECT_STATE duplicate top-level `implementation_ledger` key removed and all
  55 canonical tasks reconciled with separate implementation/verification fields.

## 15-agent integrated completion operation (2026-11-30)

- Evidence: split-set `file_state` truthfulness, canonical segment ordering,
  tombstone restore from newest custody event, case-scoped store/export guards.
- Examination: status-based deleted coverage, stale-worker cancel on recovery,
  committed-batch-safe completion with isolated memory correlation, honest
  deleted-entry labels.
- Extraction: real stdlib `.reg`, browser-history SQLite, EXIF/TIFF GPS, ID3/MP4/
  WAV/FLAC parsers with parser/version/offset/error provenance; email attachment
  digests and bounded content; warnings wired into `worker/main.py`.
- Search: FTS syntax-vs-failure classification, one bulk embedding-cache lookup,
  format-aware chunking, Qdrant stale-point reconciliation, hybrid field
  attribution, query-embedding consent gate.
- Cloud: exactly one authoritative cross-process reservation (worker-side
  `with_lease`), desktop pacing only, invalid-cache cleanup, faster lease-loss
  detection, provider RPM key normalization, bounded Retry-After.
- AI: observation-driven bounded follow-up planning with no repeated tools,
  global step/call/context caps, exact-quote validation wired into `/generate`.
- Memory/graph/intelligence: alias normalization and append-on-new-evidence,
  cycle-safe decision-preserving reconsideration, stable relationship identity,
  SQL-bounded neighbourhood retrieval and support drill-down, content-keyed
  non-destructive observation upserts via FindingService, GeoIP/map-asset states.
- GUI: authoritative support drill-down, watchlist CRUD/matches, artifact picker,
  geo kind filter and evidence navigation, persistent global-audit session.
- Master: migration 025 (content keys/status), model mappings, runner recovery
  gate fix, report-generation audit event, ledger/documentation reconciliation.

## Implementation freeze preparation (2026-11-30)

- Cloud embeddings now use the same destination-scoped consent contract as
  cloud passage analysis (`authorize_destination` in
  `app/analysis/cloud_authorization.py`): active case, active authorizing user,
  explicit consent, exact connection/endpoint/model scope, no silent fallback.
- Provider reservations expose a shared `LeaseHealth` signal; lost ownership,
  expiry, repeated renewal failure or shared-database loss stops in-flight
  transmission and releases the reservation.
- `InvestigationAgent` documentation now states its exact capability: one
  model-directed plan plus at most two bounded follow-up rounds, not iterative
  autonomous reasoning; deterministic fallback preserved.
- Commit convention documented in PROJECT_STATE.yaml, docs/TASKS.md and this
  changelog: implementation commit `82e5771c…`, prior state-only commit
  `0f5ded90…`, final published HEAD verified in the handoff.

## Final implementation sprint (2026-11-30)

- `InvestigationAgent` now has a real tool registry, a model-directed planner
  (`worker_tool_planner`) and an aggregate context path; the former keyword-only
  router is retained as a bounded fallback. All tools are read-only and
  case-scoped. Non-artifact tool results reach the prompt as structured notes.
- Worker citations now check that a cited sentence shares a distinctive term
  with its passage and append a caveat when the context was incomplete.
- Geo Map: fixed the EXIF 3-tuple unpack, added a Kind column and EXIF/IP rows,
  truthful per-kind counts, and auto-refresh on the visible Coordinates tab.
- Audit hash-chain and report-hash verification are now reachable from the GUI.
- Case bundle duplicate detection covers imported titles; oversized bundles are
  rejected before being read into memory.
- Case memory has alias normalization and a reachable correction action; lead
  reconsideration deduplicates and no longer demotes verified/rejected findings.
- Lead identities are content-based for anomalies, credentials, contradictions
  and watchlist hits; observation re-scans no longer churn lead identities.
- RelationshipSupport is the authoritative source for artifact-deletion and
  active-link filtering; reviewed relationships are preserved rather than
  deleted. Contradiction detection uses normalized grouping, bounded candidate
  processing, stable keys and an investigator review operation.
- Cloud: per-connection pacing, exact Retry-After, cancellable in-flight
  requests, bounded lease renewal retries, cache TTL cleanup, cache writes
  isolated in savepoints, and a consent gate on cloud embeddings.
- Ledger/documentation reconciled against source: 55 canonical task IDs
  (16 DONE, 32 REVIEW, 7 BLOCKED); verification remains unauthorized.

## Graph insertion and migration safety (2026-11-30)

- `RelationshipBuilder.incremental()` now flushes before reading generated
  relationship primary keys: new objects are collected separately, flushed,
  then their IDs are added to the reconciliation set. `None` IDs can no longer
  reach `reconcile_support_incremental()`.
- Deleted relationships now have their support rows removed explicitly in both
  `incremental()` and `rebuild()`, independent of SQLite foreign-key enforcement.
- `reconcile_support_incremental()` raises a descriptive `ValueError` for a
  `None` or non-integer relationship ID instead of failing on `int(None)`.
- Migration 024 documents the exact invalid-row definitions, logs removed counts
  to the Alembic migration logger, and reflects the table via `copy_from` so
  migration 023's unique constraints survive the batch rebuild.
- PROJECT_STATE.yaml head reconciled to `afbbeb57…`; P06-02 ledger entries updated.

## Graph support final defect correction (2026-11-30)

- Fixed undefined `values` in `RelationshipBuilder.incremental()`: initialized
  before the `affected_keys` conditional so artifacts without extracted
  entities still follow the incremental path.
- Migration 023 now deduplicates exact artifact/evidence support rows (earliest
  `created_at`, tie-broken by lowest id) before adding unique constraints, so it
  is safe on existing databases.
- Added `ck_rel_support_single_source` CHECK constraint (artifact XOR evidence)
  to the `RelationshipSupport` model and migration 024 (not executed).
- PROJECT_STATE.yaml head reconciled; obsolete GitHub publication blocker
  removed after verifying commit 2fb0f48 is in no remote branch and the release
  tree is free of AURORA-SPLIT/*.img files.

## Graph support integrity (2026-11-30)

- Split support maintenance into `populate_support_full()` (backfill) and
  `reconcile_support_incremental()` (affected relationships only).
- Incremental support reconciliation validates case ownership, inserts missing
  references and removes obsolete references only for affected relationships.
- Replaced JSON LIKE support queries with indexed `RelationshipSupport` lookups.
- Added unique constraints on (relationship_id, artifact_id) and
  (relationship_id, evidence_id) via migration 023 (not executed).
- Removed broad exception swallowing in support paths; failures propagate.

## Final master batch (2026-11-30)

- Idempotent normalized `RelationshipSupport` backfill with foreign-key
  validation and obsolete-support cleanup (`app/analysis/relationships.py`).
- Replaced JSON LIKE support lookups with indexed `RelationshipSupport`
  queries in `RelationshipBuilder.incremental()`.
- Verified audit hash-chain and report-hash verification entry points remain
  available (`AuditService.verify_chain`, `ReportService.verify_report_hash`).
- PROJECT_STATE.yaml reconciled to the actual release HEAD.
- All changes PARTIALLY IMPLEMENTED; verification AWAITING_OWNER_AUTHORIZATION.

## Batch 07 (2026-11-30)

- Cross-process provider request-slot coordination via SQLite reservations
  (`app/analysis/provider_budget.py`, `CloudSlotReservation`, migration 020).
- Non-destructive contradiction reconciliation with full candidate coverage
  (`app/analysis/contradiction_service.py`).
- Structured lead reconsideration history and mismatch leads
  (`LeadReconsideration`, migration 021, `app/analysis/case_memory_correlation.py`).
- Source-support-aware incremental graph retrieval (`app/analysis/relationships.py`).
- All statuses PARTIALLY IMPLEMENTED; verification AWAITING_OWNER_AUTHORIZATION.

## Batch 06 (2026-11-30)

- Config-driven worker cloud concurrency trusted-config sync and capped
  exponential backoff with jitter (`worker/main.py`,
  `app/analysis/cloud_scheduler.py`, `app/config.py`, `app/analysis/cloud_queue.py`).
- Non-destructive, sliding-window contradiction detection with affected-artifact
  scoping (`app/analysis/contradiction_service.py`, `app/analysis/service.py`).
- Neighbourhood-only relationship loading in incremental graph
  (`app/analysis/relationships.py`).
- Lead review routed through FindingService with review notes
  (`app/ui/pages/investigation_tools_page.py`).
- EXIF/IP geographic ingestion into local Geo Map (`app/analysis/geo.py`,
  `app/ui/pages/entities_timeline_page.py`, `app/config.py`).
- All statuses PARTIALLY IMPLEMENTED; verification AWAITING_OWNER_AUTHORIZATION.

## Master implementation batch (2026-11-29)

- Real Registry hive / EVTX / audio-video metadata parsers in
  `worker/extended_extraction.py`, wired into `worker/main.py::extract_text_content`
  (P03-02, PARTIALLY IMPLEMENTED — optional deps required).
- Locally rendered offline Geo Map canvas in
  `app/ui/pages/entities_timeline_page.py::_GeoMapCanvas` (P07-05, PARTIAL).
- Two-phase bounded concurrent cloud processing in
  `app/analysis/cloud_queue.py` and semaphore in `worker/main.py`
  (P09-02, PARTIAL).
- Config-driven cloud concurrency/pacing in `app/config.py` and
  `app/analysis/cloud_scheduler.py` (P09-02, PARTIAL).
- Stable contradiction candidate identity and bounded grouping in
  `app/analysis/contradiction_service.py` + migration 019 (P07-04, PARTIAL).
- Actual dependent-lead re-evaluation on correction in
  `app/analysis/case_memory_correlation.py` (P06-01, PARTIAL).
- Added `AGENTS_STRICT_REPORTING.md` and task ledger in `PROJECT_STATE.yaml`.
  Verification remains AWAITING_OWNER_AUTHORIZATION; no tests were run.

## Unreleased (Phase 00 consolidation)

- Added `docs/ARCHITECTURE.md`, `docs/REQUIREMENTS.md`, `docs/TASKS.md`,
  `docs/ACCEPTANCE.md`, `docs/CHANGELOG.md`.
- Updated `PROJECT_STATE.yaml` (testing_authorized=false, current_phase=00).
- Appended Phase 00 consolidation decision to `docs/DECISIONS.md`.

## 2026-11-28 (uncommitted working tree)

- Cross-source autonomous lead review: `app/analysis/cloud_leads.py`,
  `task="correlation"` in cloud client/worker, `Lead:` handling and
  `_save_investigation_lead` in AI analysis page, runner scheduling,
  throttling in cloud queue.
- Case-scoped follow-up memory and worker prompt hint.
- Local case notes (`Remember:`/recall) via `app/ai/case_memory.py`.
- Context allocation fix in `worker/main.py::prepare_evidence`.
- Case privacy / destination-scoped cloud consent (migration 009).
- Embeddings `disabled` provider; named cloud chat route `/generate/case-chat`.

## 2026-11-28 (committed)

- `d5f9e53` Add consent-scoped cloud analysis of extracted evidence (29 files).
- `456bae9` checkpoint: preserve local desktop integration work.
- `5a8fa59` docs: add synthetic investigation walkthrough fixture.
- `50a1ef4` docs: record green frozen-tree gate and close eligible tasks.
- `f7252e8` docs: record P10-01 integration and frozen-tree gate requirement.
- `c676c36` P10-01 repair artifact deletion, diagnostics thread lifecycle.
- `2fb0f48` integrate: close review defects and validate image reader matrix.
- `f2614ce` test(P02-03): validate image readers and filesystem matrix.
