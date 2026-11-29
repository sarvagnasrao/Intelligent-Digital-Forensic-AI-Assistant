# Strict Implementation Reporting Protocol (Permanent)

This protocol applies to ALL IDFA development sessions, parallel agents, individual tasks, implementation batches and final handoffs. Generic completion summaries are not acceptable.

## Report after every individual job

After completing each task, immediately produce an implementation report. Do not wait until the entire batch is finished.

### A. Task identification
- Workstream number and task ID.
- Exact task description and original requirement.
- Actual implementation status.

### B. Files modified
Exhaustive list. For every file:
- Exact relative path.
- Created / modified / deleted.
- Functions, classes or methods changed.
- Purpose of each modification.
Never report a file as modified unless it appears in the actual Git diff.

### C. Actual implementation details
- What was implemented and how it works.
- Which components call it and how it integrates.
- Database models involved.
- Whether migrations are required.
- Whether the feature is connected to the real production workflow.
Use exact function and class names.

### D. Before-and-after behavior
- Previous behavior.
- New behavior.
- Limitation removed.
- Remaining limitations.
Do not claim performance improvements without measured evidence; describe intended improvements separately.

### E. Implementation completeness
Use exactly one status:
- IMPLEMENTED, PARTIALLY IMPLEMENTED, BLOCKED, NOT IMPLEMENTED.
Never use IMPLEMENTED merely because a class, helper or UI component exists.

### F. Integration coverage
Callers, services, worker routes, DB models, GUI pages, background jobs, configuration dependencies. Explicitly identify missing integration.

### G. Outstanding work
List every unfinished requirement. Do not omit limitations to make a task appear complete.

## Parallel agent reporting
Every agent returns a report using the same structure. The coordinator collects reports, inspects actual modified files, compares with Git diff, identifies overlapping modifications, resolves conflicts, identifies missing dependencies, and produces a consolidated report. An agent claim is not proof; do not accept unverified completion claims.

## Source-level verification
Allowed: source inspection, caller review, Git diffs, model definitions, migration review (no execution), signature checks, import consistency, manual execution-path tracing.
Prohibited: tests, app/worker launches, migrations, benchmarks, live API probes, packaging builds, CI.
Label conclusions:
- SOURCE-INSPECTED
- RUNTIME-UNVERIFIED
- DEPENDENCY-UNAVAILABLE
- OWNER-VERIFICATION-PENDING
Never describe static inspection as runtime verification.

## Git diff accountability
At batch end inspect git status, diff --stat, diff --name-status, diff, log. Report:
1. Files created.
2. Files modified.
3. Files deleted.
4. Migrations added.
5. Documentation files changed.
6. Test files changed (must remain zero).
7. Uncommitted files.
8. Files in commit.
9. Commit SHA.
10. Remote SHA.
Do not invent counts or commit information.

## Task completion accountability
Maintain a task-level implementation ledger in PROJECT_STATE.yaml with: task ID, description, implementation status, modified files, integration status, migration requirement, external dependencies, verification status, remaining work.
Do not mark a parent workstream complete if any mandatory child task remains incomplete. Do not change verification status to VERIFIED. testing_authorized must remain false.

## Final batch report
Include summary (tasks planned/implemented/partial/blocked/not implemented), detailed task table, production changes, architecture changes, database changes, security, performance (intended vs measured), outstanding blockers, Git publication details, verification statement.

## Strict honesty rules
Never claim a workstream complete after one file. Never claim agent completion without inspection. Never report intended functionality as implemented. Never report dependency detection as a parser. Never report a coordinate table as a Geo Map. Never report a tool registry as an autonomous agent. Never report a semaphore as end-to-end cloud concurrency. Never report a database export as complete restoration. Never report documentation as production implementation. State exactly what remains. State uncertainty when source inspection cannot establish correctness.

## Reporting format
Use concise technical tables. Avoid generic phrases like "improved performance", "enhanced intelligence", "better integration", "completed architecture", "production ready". Precise example: "Modified RelationshipBuilder.incremental() to retrieve entities via affected artifact IDs and indexed shared-value queries; it still loads all EntityRelationship rows, so the update is not fully neighbourhood-bounded."
