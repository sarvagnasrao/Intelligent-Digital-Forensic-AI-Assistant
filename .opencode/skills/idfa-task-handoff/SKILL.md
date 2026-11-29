---
name: IDFA task handoff
description: Use for "continue", "current task", "next task", task review or handoff in the IDFA project. Returns the exact next action from the live ledger, dependencies and verification record. Read-only status questions leave the ledger untouched.
---

## Procedure
1. Read `PROJECT_STATE.yaml` (`current.active_task`, `head`, `next_eligible_task`, `blockers`, `tasks.<ID>`).
2. Read `docs/verification/<ID>.md` and that task's acceptance criteria in `docs/MASTER_IMPLEMENTATION_PLAN.md`.
3. Check dependencies are DONE. Return one exact next action: repo-relative file + function, acceptance criterion, unresolved issue.
4. Status-only ("what is the current task?") stops after reporting. Do not edit ledger, code or docs.
5. On actual resume, verify `git rev-parse --short HEAD` matches the ledger `head`; treat any dirty files as preserved user work.

## Entry points
`PROJECT_STATE.yaml`, `docs/MASTER_IMPLEMENTATION_PLAN.md`, `docs/verification/`, `docs/DECISIONS.md`.

## Cheapest verification
Read the ledger entry plus `git rev-parse --short HEAD`. No test run for a status question.

## Stay unloaded when
Fixing a concrete traceback or making a one-file change — use `idfa-debug-tests`.
