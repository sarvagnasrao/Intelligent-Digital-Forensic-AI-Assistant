# IDFA — Append-only Decision Log

This file records scope, architecture and workflow decisions. Do not rewrite earlier entries; add a new dated entry with a decision ID and link it to a task ID from `docs/MASTER_IMPLEMENTATION_PLAN.md`.

## D-2026-11-27-001 — Canonical roadmap and ledger

- **Task:** P00-01
- **Decision:** `docs/MASTER_IMPLEMENTATION_PLAN.md` is the single implementation roadmap and `PROJECT_STATE.yaml` at the repository root is the single live progress ledger. `PROJECT_IMPLEMENTATION_AUDIT.md` and `PROJECT_COMPLETION_BACKLOG.md` remain immutable historical evidence.
- **Rationale:** consolidate original objectives, audit results and backlog under permanent phase/task IDs; prevent competing roadmaps and retrospective promotion of code claims into verified acceptance.
- **Impact:** every future agent must read the plan and ledger before work, follow the task lifecycle, and record verification under `docs/verification/<TASK-ID>.md`.

## D-2026-11-27-002 — Preserve the audited working tree

- **Task:** P00-01
- **Decision:** preserve the seven modified tracked files and all untracked evaluation, fixture, documentation and runtime directories recorded at reconciliation. Do not reset, clean, switch branches or merge `newww`.
- **Rationale:** these are user work and evidence; the audit explicitly required preservation.
- **Impact:** structure-only changes must be committed separately, with approval, from pre-existing uncommitted work.

## D-2026-11-27-003 — Worker authentication not found

- **Task:** P00-01 (evidence for P01-01)
- **Decision:** no per-launch worker credential, request authentication or registered-path authorization was found in `worker/main.py` at the reconciled checkout. The `api_key` field in `GenerateRequest` is a cloud-provider key, not worker authentication.
- **Rationale:** independent source inspection of all worker endpoints and request models found no `Depends`, `Security`, bearer-token or shared-secret enforcement.
- **Impact:** P01-01 remains the next critical security task after P00-01/P00-02; do not mark P01-01 DONE or duplicate earlier work.

## D-2026-11-27-004 — Commit gate for the reconciliation task

- **Task:** P00-01
- **Decision:** the reconciliation and structure records were verified but initially not committed, because the working tree contained pre-existing user changes and remote/commit actions required explicit approval.
- **Rationale:** task lifecycle requires reviewed, isolated commits; mixing the user's uncommitted work into a setup commit would destroy provenance.
- **Impact:** P00-01 was held in REVIEW until approval. See D-2026-11-27-006 for the approved resolution.

## D-2026-11-27-005 — College-demo delivery target

- **Task:** P11-01, P11-02, P11-03, P12-01, P12-03
- **Decision:** the delivery target is a prepared Windows demonstration laptop with one documented setup. After setup, double-clicking `START_IDFA.bat` or its desktop shortcut must open a usable application. P11-01 covers startup/status/shutdown, second launch, occupied port, missing dependency and restart. P11-02 covers reproducible local prerequisites, models and offline assets. P11-03 covers fresh-checkout or fresh-profile setup, safe data migration, restart and preservation of existing cases. P12-01 runs the full investigator workflow with networking disabled after setup. P12-03 delivers a short demo guide with exact launcher, prerequisites, fixture, expected results and recovery steps. A production installer, uninstaller, code signing and public distribution are outside this delivery.
- **Rationale:** final-year college demonstration, not commercial release.
- **Impact:** all 22 FRs and mandatory extensions, including offline Geo Map, remain in scope. No task ID is removed or renumbered; only the affected acceptance wording is narrowed. No security, privacy, integrity or recovery requirement is relaxed.

## D-2026-11-27-006 — Approval and closure of P00-01

- **Task:** P00-01
- **Decision:** the user approved local commits, routine engineering decisions and continuation through eligible tasks. A structure-only commit was made (`c8f730f6d086b860037ae991dff5f92b6839578b`), followed by a narrow ledger closure commit (`643cd2a`). P00-01 is DONE. P00-02 starts in the same session.
- **Rationale:** the prior approval gate is satisfied; no push or merge was authorized.
- **Impact:** pre-existing uncommitted work remains untouched. The next task is P00-02; P01-01 remains blocked by it.

## D-2026-11-27-007 — Simplified AI page contract

- **Task:** P00-03 (test/production contract reconciliation)
- **Decision:** the working-tree `_apply_clean_ui()` behaviour is the current investigator-facing contract: model/mode selectors, cloud consent and save-finding controls are hidden; prompt, Send, Clear Context and citation panel remain visible. P00-03 test fixes assert this contract rather than the older visible-control layout. P05-02/P08-01 will decide whether save/consent need a reachable alternative path.
- **Rationale:** preserve the user-requested clean AI page while making stale GUI layout tests truthful; no assertions were removed or weakened, only realigned to the active UI.
- **Impact:** `tests/test_ai_model_selector_isolated.py` and `tests/test_ai_responsive_layout.py` assert hidden advanced controls and visible core controls. Bulk-intake tests assert the deliberate disabled state while preserving helper-level segment checks.

## D-2026-11-27-008 — Approved college-project delivery scope

- **Task:** P11-01, P11-02, P11-03, P12-01, P12-03
- **Decision:** the final target is a complete, functional, professionally presented college final-year project, not a commercially deployable forensic product. Standalone Windows installer, Inno Setup packaging, distributable offline bundle, enterprise deployment, production certification and cross-platform distribution are no longer required. All 22 FRs, the mandatory extensions (including offline Geo Map), forensic image examination, integrity, extraction/indexing, exact/lexical/semantic/hybrid retrieval, grounded local AI, entities/relationships/interactive graph, timeline, anomaly detection, credential review, watchlists, contradiction detection, findings, reports, audit/custody, case import/export, professional GUI, performance and one-click launch/safe shutdown remain mandatory. Reasonable security, authorization, privacy and evidence-integrity safeguards are retained.
- **Rationale:** the owner approved a narrower delivery target while preserving the full functional workflow.
- **Impact:** Phase 11 and Phase 12 acceptance wording is revised under the same permanent task IDs. No task is renumbered or removed; no functional requirement is relaxed.

## D-2026-11-27-009 — Bulk-intake state supersedes D-007 wording

- **Task:** P02-02
- **Decision:** D-2026-11-27-007 recorded bulk/folder intake as deliberately disabled during P00-03 repair. P02-02 now re-enables it with strict segment grouping, duplicate/incomplete-set reporting, already-registered skips, per-item commit/audit, explicit partial results and read-only `file_health`. `tests/test_bulk_intake_disabled_ui.py` was rewritten to assert that safeguarded enabled contract; grouping and partial-result behaviour is covered by `tests/test_bulk_intake.py` and `tests/test_bulk_evidence_intake.py`.
- **Rationale:** the disabled state was a temporary safety measure, not the final acceptance contract; retaining stale assertions would hide real regressions.
- **Impact:** D-007's bulk-intake sentence is historical only. P01-04 independent hashing, P01-06 actor enforcement and P02-01 archived-case guards remain unchanged.

## D-2026-11-27-010 — Project-local automatic OpenCode routing

- **Task:** developer tooling (no permanent project task ID)
- **Decision:** a repo-local OpenCode 2.4.2 plugin under `.opencode/plugins/idfa-router` runs once per admitted prompt (including follow-ups), uses one bounded local Graphify lookup and selects skills from `.opencode/skills/`. It is registered only by directory discovery, never also in `opencode.json`, and the repo-local `graphify` skill overrides the stale global 0.9.104 skill. Generated graph/cache output is ignored by Git; Graphify and OpenCode are not app dependencies. No installer was run and no work tree data was indexed.
- **Rationale:** shorten request-to-verified-result time without a per-prompt LLM call; keep configuration portable across restarts and models.
- **Impact:** AGENTS.md gains one short routing section. Model compliance is no longer required for skill selection; detailed traces remain opt-in via `IDFA_ROUTER_TRACE=1`. Evidence: `docs/verification/OPENCODE_WORKFLOW.md`.

## D-2026-11-27-011 — P02-03 native reader coverage limit

- **Task:** P02-03
- **Decision:** native pytsk3 validation was completed for FAT12, FAT32, synthetic MBR/GPT containers and segmented RAW (including byte-accurate cross-boundary reads and a later segment mount). EWF decompression, later EWF segment reading, and FAT16/NTFS/exFAT/ext2/3/4 reader support are **not** validated: this checkout has no real EWF fixture and no synthetic image for those filesystems. The worker now fails explicitly for an EWF name when `pyewf` is unavailable instead of silently reading compressed bytes as raw; random-byte tests assert only the honest error contract.
- **Rationale:** do not manufacture green results by mocking native checks or claiming unsupported formats work.
- **Impact:** P02-03 stays REVIEW/BLOCKED for the missing-fixture portion, not DONE. A later task may add synthetic fixtures or libewf acquisition tooling and re-run the same acceptance criteria. No task ID is removed or relaxed.

## D-2026-11-28-012 — Owner-directed implementation-first demo pass

- **Task:** P04-01, P05-02, P06-02, P08-01, P11-01 and other existing tasks.
- **Decision:** implement the investigator workflow ahead of verification-only
  dependencies for the college demonstration. Do not run pytest, add tests,
  repeat the suite audit, initiate a review cycle, or run the full gate during
  this pass. Preserve historical evidence and all existing task IDs.
- **Rationale:** the owner needs a usable walkthrough urgently.
- **Impact:** implementation is explicitly unverified and cannot be marked
  DONE solely on this pass. Actual security and data dependencies remain in
  force. The earlier clean-AI-page decision D-007 is superseded only for the
  now-visible draft-finding action; AI findings still require human review.

## D-2026-11-28-013 — One Settings choice for case AI

- **Task:** P05-02.
- **Decision:** Choose the case-chat connection and model using one **AI to use**
  field in Settings. Keep the choice out of the case composer. Put per-case
  cloud consent and revocation in **Case privacy**.
- **Impact:** Background analysis and semantic search retain their own settings.
  For a saved cloud choice, the worker reads the enabled connection, model and
  protected credential from its trusted config path and verifies case consent
  before egress. The named route fails on older workers instead of sending
  the question through their global cloud configuration.

## D-2026-11-29-001 � Phase 00 consolidation and architecture freeze

- **Status:** APPROVED (owner instruction, Phase 00).
- **Decision:** Abandon uncontrolled feature-by-feature development. All future
  work follows the permanent dependency-driven master plan in
  docs/MASTER_IMPLEMENTATION_PLAN.md. Canonical branch remains
  integration/idfa-desktop-20261128 at d5f9e53a14ae761d82c6946b896fecff8afba583
  (plus the uncommitted Phase 00/lead-review work). improvement/gui-polish
  (9ff5fb9) is an ancestor and contains no remote-only commits.
- **Rules:** No tests, benchmarks, live API probes, or app launches until the
  owner authorizes testing. No schema changes in Phase 00. No force-push,
  no discard of uncommitted work, no exposure of keys/evidence/case DBs.
- **GitHub:** Push is blocked because outgoing commit 2fb0f48 contains
  orensic_case_kit/evidence/DISK-03_SplitRaw/AURORA-SPLIT.001/.002/.003.
  Branch integration/idfa-desktop-20261128 does not exist on origin, so no
  remote SHA/commit URL. CI (portable-quality.yml) triggers on push only to
  improvement/gui-polish and improvement/forensic-hardening-roadmap, and on
  pull requests; pushing this branch alone would not trigger tests, but
  publication still awaits owner approval of a clean branch.
- **testing_authorized:** false.


## D-2026-11-30-009 — Purpose-scoped cloud consent and single provider lease
Purpose-specific authorization is required for cloud chat, evidence analysis,
embeddings and investigation planning. Multiple exact destinations may coexist
per case; revoking one destination or purpose never revokes another. Legacy
case-level consent remains a compatibility fallback for chat/evidence only.
Every outbound provider request holds exactly one authoritative cross-process
lease; desktop-side components use only local pacing/semaphores. Cancelling a
local provider task stops local transmission but is never reported as confirmed
remote termination. Canonical mapping: P01-03 (consent/secrets), P05-02 (AI
workflow), P09-02 (cloud resource governance). No new canonical task ID was
created because the work closes existing requirements.

## D-2026-11-30-010 — Relationship support source lifecycle
RelationshipSupport rows are active normalized provenance, not permanent
historical records. Source references use ON DELETE CASCADE so a deleted
artifact or evidence row cannot leave a neither-source row that violates the
migration 024 CHECK. Investigator decisions, details and audit/custody history
remain on EntityRelationship and in the audit trail. Migration 026 rebuilds
the table without rewriting published migrations 022-024.


## D-2026-11-30-011 — Implementation freeze and consent transition
Migration 027 is the sole consent authority. Legacy case-level flags are
display-only and never imply a purpose/destination grant; no implicit broadening
occurs. Investigators must explicitly grant chat, evidence, embeddings and
planning destinations in Settings. Planning consent is bound to the local worker
route computed by `planning_consent_scope`, not to a cloud chat endpoint.
Every outbound provider request holds exactly one canonical provider-account
reservation; coordination failure denies the request. Implementation is frozen:
further feature work requires a new owner decision. Verification remains
unauthorized (`testing_authorized: false`).


## D-2026-11-30-012 — Scoped runtime verification authorization
Owner approval PROCEED authorizes, only inside an isolated verification workspace:
trusted dependency installation, environment preparation, database backups,
Alembic migration execution on disposable copies, application/worker launches,
existing automated test execution, integration checks, synthetic evidence
examination, bounded local benchmarks, native Windows GUI verification and
confirmed production defect correction.

The authorization is NOT unrestricted. It does not permit migrating the original
production database, relocating user data, modifying original evidence, external
AI probes, large model/licensed dataset downloads, test-file changes, packaging
or installer builds, unauthorized CI, force-push or history rewriting. Original
branches, stashes, evidence, databases and configuration remain preserved.
`testing_authorized: true` in PROJECT_STATE.yaml refers only to this scoped
authorization and must be narrowed again once verification is closed.
