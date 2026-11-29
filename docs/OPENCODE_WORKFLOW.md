# IDFA — project-local OpenCode workflow

This checkout routes every human prompt automatically. No special wording is
needed. The setup is repository-local and survives a restart or a model change.

## Verified environment (observed 2026-11-27)

| Item | Observed value |
|---|---|
| OpenCode CLI / Desktop | `opencode v2.4.2` (`opencode-cli.exe` in `resources\`, Desktop `OpenCode.exe`) |
| Active repository root | `D:\IDFA\Intelligent-Digital-Forensic-AI-Assistant` |
| Branch | `improvement/gui-polish` |
| Graphify CLI | `graphify 0.9.108` at `C:\Users\sarva\.local\bin\graphify.exe` |
| Developer graph | `graphify-out\graph.json`, 5,993,131 bytes, 5,762 nodes |
| Node (rule test runner) | `v26.12.0` |
| Hook API | V2 `ctx.session.hook("prompt", …)`; mutable `prompt.text`, `prompt.files`, `prompt.skills`, `metadata`, `delivery` |

The pre-existing global `~/.claude/skills/graphify` is version 0.9.104 and its
auto-refresh fails on this machine (access denied). The project-local
`.opencode/skills/graphify/SKILL.md` has higher precedence, so it is the single
authoritative integration for this checkout. No `graphify install` was run, no
`AGENTS.md` content was replaced by an installer, and Graphify/OpenCode are not
dependencies of the demonstration app.

## Files

- `AGENTS.md` — one short "Per-prompt routing" section.
- `.opencode/plugins/idfa-router/index.js`, `routing.js`, `package.json` — the
  per-prompt hook (discovered from `.opencode/plugins/`; intentionally **not**
  also registered in `opencode.json`, so it is loaded once).
- `.opencode/skills/<id>/SKILL.md` — `idfa-task-handoff`, `idfa-debug-tests`,
  `idfa-forensic-integrity`, `idfa-worker-access`, `idfa-storage-recovery`,
  `idfa-search-grounding`, `idfa-desktop-qa`, `idfa-windows-launch`, `graphify`.
- `.graphifyignore` — approved development source/docs only; excludes case
  evidence, runtime databases, secrets, model caches and generated artifacts.
- `scripts/idfa_route_check.ps1` — one-command diagnostic.
- `scripts/idfa_route_test.mjs` — deterministic rule + bounded-graph check.
- `scripts/graphify_update.ps1` — lead-owned incremental graph update.
- `.gitignore` — ignores generated `graphify-out/` and `.opencode/cache/`.

## Behavior

The hook runs once on prompt admission (including follow-ups in the same
session), not before every model call, and not for synthetic messages, shell
messages, compaction or subagent output. It:

1. Resolves the task: explicit `Pxx-xx` ID, else this session's remembered task,
   else the live `current:` block of `PROJECT_STATE.yaml`. Task memory is
   session-scoped, so a fresh session follows the ledger, not another session's
   stale task. `continue` inherits; a new request does not.
2. Runs **one** bounded Graphify CLI lookup (`execFileSync` with an argument
   array, ~4 s timeout, 16 KB output cap, ~700-token budget) and attaches a
   small derived context file. Status questions reuse cached derived context
   and read the live ledger instead of querying the graph.
3. Selects matching skills, preserves explicit selections, and deduplicates by
   ID. It never makes a second LLM call to classify a prompt.

Raw prompt text and case contents are never written to cache files or used as
graph queries. The cache key includes the worktree path, graph mtime/size, a
`git status --porcelain=v1` hash (so uncommitted source changes invalidate it),
the derived query and the active task. Full graph rebuilds are never on the
per-prompt path.

Read-only / no-tools / plan-only requests skip the graph subprocess and all
disk writes; skills are still selected. Plugin-originated and `[IDFA-ROUTER]`
messages are ignored, preventing recursive routing.

## Cheap verification

```powershell
# Deterministic: no model call, no ledger change
node scripts\idfa_route_test.mjs

# Observed state: plugin loaded, skills present, graph file, one bounded query
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\idfa_route_check.ps1

# Opt-in detailed trace: set before starting OpenCode
$env:IDFA_ROUTER_TRACE = '1'
```

Day-to-day output is quiet; `IDFA_ROUTER_TRACE` is the only verbose switch.

## Live-session routing tests

Results, exact commands, observed hook metadata and cold/warm timings are
recorded in `docs/verification/OPENCODE_WORKFLOW.md`.

## Local commit

The tooling change is its own local commit on `improvement/gui-polish` with
subject `tools: project-local OpenCode prompt routing with Graphify and IDFA
skills`. No push, merge or remote change was made; its exact SHA is the latest
`tools:` entry in `git log --oneline`.
