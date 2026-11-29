# IDFA Task Breakdown

Canonical, machine-readable task state lives in `PROJECT_STATE.yaml` (tasks section).
This file is the human-readable index. Do not renumber or delete task IDs; append
new ones with a decision entry in `docs/DECISIONS.md`.

## Implementation reporting protocol
All task implementation reports MUST follow `AGENTS_STRICT_REPORTING.md`. For each
completed task: report task ID, actual Git diff file list, exact functions/classes
changed, before/after behavior, one status (IMPLEMENTED / PARTIALLY IMPLEMENTED /
BLOCKED / NOT IMPLEMENTED), integration coverage and outstanding work. Maintain
`implementation_status` and `verification_status` separately in PROJECT_STATE.yaml;
`testing_authorized` remains false. Never mark a task IMPLEMENTED from a class,
helper, UI shell, coordinate table, tool registry, semaphore, export, or doc entry.

## Phase 00 — Project consolidation
- P00-00 Initial implementation audit — DONE
- P00-01 Reconcile checkout and establish canonical ledger — DONE
- P00-02 Reproducible Python runtime and test environment — DONE
- P00-03 Diagnose full-suite stall and existing regression — DONE
- P00-04 Quality gates and CI — DONE
- P00-05 (this phase's docs) Architecture freeze and control files — IN PROGRESS

## Phase 01 — Forensic foundation
P01-01..P01-08 (worker auth, registered-evidence authorization, secrets/consent,
copy integrity, backup/restore, service-boundary authorization, AI context
containment, auth lifecycle). All DONE per ledger.

## Phase 02 — High-performance ingestion
P02-01 case lifecycle — DONE; P02-02 bulk intake — DONE; P02-03 image readers —
REVIEW (EWF/FAT16/NTFS/exFAT/ext fixtures missing, D-2026-11-27-011);
P02-04 examination queue/coverage/recovery — PLANNED; P02-05 deleted-file
examination — PLANNED.

## Phase 03 — Artifact extraction
P03-01..P03-05 — PLANNED (text/PDF/Office/contacts, structured, email,
image+OCR, audio/video).

## Phase 04 — Search and indexing
P04-01 FTS repair — IN PROGRESS; P04-02 embeddings/index lifecycle/hybrid —
PLANNED; P04-03 retrieval benchmark — PLANNED.

## Phase 05 — AI engine
P05-01 grounded context/citations — PLANNED; P05-02 AI model lifecycle/workflow
— IN PROGRESS; P05-03 AI accuracy/refusal eval — PLANNED.

## Phase 06 — Investigation intelligence
P06-01 entity extraction/normalization — IN PROGRESS; P06-02 knowledge graph —
IN PROGRESS; P06-03 timeline — PLANNED.

## Phase 07 — Advanced capabilities
P07-01 anomaly, P07-02 credentials, P07-03 watchlists, P07-04 contradiction,
P07-05 offline Geo Map (IN PROGRESS, text inspector only), P07-06 comparison.

## Phase 08 — Investigator interface
P08-01..P08-05 — PLANNED.

## Phase 09 — Optimization
P09-01..P09-03 — PLANNED.

## Phase 10 — GUI acceptance
P10-01 thread lifecycle — DONE; P10-02 navigation — PLANNED; P10-03 native
Windows visual/accessibility — PLANNED.

## Phase 11 — Deployment
P11-01 setup/launcher/shutdown — IN PROGRESS; P11-02 assets/installer —
PLANNED; P11-03 clean install/upgrade/uninstall — PLANNED.

## Phase 12 — Release
P12-01..P12-03 — PLANNED.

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

All Phase 01 tasks are DONE per the ledger.
