# Verification — permanent project-local OpenCode routing workflow

- Date: 2026-11-27
- Repository: `D:\IDFA\Intelligent-Digital-Forensic-AI-Assistant`
- Branch: `improvement/gui-polish`
- Scope: developer tooling only. No IDFA application source, case data, ledger
  task status or verification record for a project task was changed by this work.

## Observed environment

| Item | Observed value | How observed |
|---|---|---|
| OpenCode | `opencode v2.4.2` | `opencode-cli.exe --version`; log `cli starting version=2.4.2 channel=latest` |
| Executables | `C:\Users\sarva\AppData\Local\Programs\ai.opencode.desktop\resources\opencode-cli.exe`, Desktop `OpenCode.exe` | `Get-Command`, directory listing |
| Graphify | CLI `0.9.108`; installed Python metadata `graphifyy 0.9.104` (global skill 0.9.104) | `graphify --version`, `graphify --help` warning |
| Graph | `graphify-out\graph.json`, 5,993,131 bytes, 5,762 nodes | `Get-Item`, `graphify query` header |
| Node | `v26.12.0` | `node --version` |
| Skill discovery | `.opencode/skills` watched by the server; `.opencode/plugins/idfa-router` loaded | OpenCode log `loading plugin ... idfa-router/index.js`; `opencode plugin list` |

The global `~/.claude/skills/graphify` is 0.9.104 and its auto-refresh fails on
this machine (`WinError 5` on `references`). The repo-local
`.opencode/skills/graphify/SKILL.md` has higher precedence (V2 skill precedence:
project `.opencode/skills` > global compatibility), so it is the single
authoritative Graphify integration for this checkout. `graphify install` was
**not** run and no installer rewrote `AGENTS.md`.

## Supported API used

V2 docs (fetched from `https://opencode.ai/docs/build/plugins/server` and
`https://opencode.ai/docs/build/plugins`) document:
`ctx.session.hook("prompt", event => …)`, a mutable draft with `event.prompt.text`,
`event.prompt.files`, `event.prompt.skills`, `event.metadata` and `event.delivery`;
prompt hooks run once at admission; files and skills added by a hook follow the
normal resolution path; local plugins under `.opencode/plugins/` load
automatically. `PromptInput.SkillAttachment` requires only `id`, so the hook
adds `{ id }` and never a `name` field.

The plugin is registered **only** by directory discovery. It is intentionally
absent from `opencode.json` so it cannot be loaded twice.

## Commands and results

Workdir: repo root. Python is `C:\Users\sarva\AppData\Local\Programs\Python\Python312\python.exe`.

### 1. Deterministic rule check (no model call)

```
node scripts\idfa_route_test.mjs
# idfa route rules: 32 checks passed
# ledger: task=P00-04 head=fc74936c13b712e870305edb1cc6848772b826df next=P00-04
# graph: graph, 3 compact paths (e.g. - app/evidence/models.py)
```
Exit 0. Checked: all five requested prompt examples, missing-graph fallback
(`graph missing`), dirty-worktree cache-key hash, read-only detection, recursion
guard, status/continue/new-work classification, bounded query length, and a
repo-relative source hint (`app/evidence/models.py`).

### 2. Diagnostic command

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\idfa_route_check.ps1
```
Observed: OpenCode v2.4.2; plugin `idfa-router` listed from the local path; all
nine skills `present`; graph 5,993,131 bytes modified 2026-11-27 14:57:20; one
bounded query returned `NODE Evidence [src=app/evidence/models.py loc=L41 …]`;
live ledger fields read correctly (`head: fc74936…`, `active_task: P00-04`).

### 3. Real prompt admission in fresh sessions

Each `opencode run` below used an ordinary prompt with no mention of Graphify or
skill names. Evidence was read **read-only** from OpenCode's `opencode.db`
(`session_v2`, `session_message`, `kv`) with `mode=ro`. The hook ran once per
admitted prompt; the persisted user message carries `metadata.idfa-router` and
the resolved `skills` array with loaded skill bodies.

| Session | Prompt (ordinary) | Model | Selected skills | Graph state | Attached derived file |
|---|---|---|---|---|---|
| `route-status`, `rt1`, `rt2`, `rt3` | “What is the current task?” | `console-google/gemini-4-neon`, `google/gemini-2.5-flash-lite` (×2), `github-copilot/auto` | `idfa-task-handoff` | `ledger` | 0 |
| `rt4` | “Why does the app hang when I close the examination window?” | `google/gemini-2.5-flash-lite` | `idfa-desktop-qa`, `idfa-debug-tests` | `graph` | 1 |
| `rt8` | “The copied split image fails verification on the second segment.” | `google/gemini-2.5-flash-lite` | `idfa-forensic-integrity`, `idfa-debug-tests` | `graph` | 1 |
| `rt6` | “The answer cites the wrong document. Find where the citation changes.” | `google/gemini-2.5-flash-lite` | `idfa-search-grounding` | `graph` | 1 |
| `rt7` | “Double-clicking Start IDFA opens twice.” | `google/gemini-2.5-flash-lite` | `idfa-windows-launch` | `graph` | 1 |
| `rt12` | “The SQLite database will not reopen after restore; restart fails.” | `google/gemini-2.5-flash-lite` | `idfa-storage-recovery`, `idfa-debug-tests` | `graph` | 1 |

Example persisted metadata (`rt8`):
`{"task":null,"skills":["idfa-forensic-integrity","idfa-debug-tests"],"query":"evidence hash segmented image examination artifact custody failing test exception traceback timeout flaky reproduction teardown","graph":"graph"}`.
The original user text is unchanged in the message; unrelated skills are absent
from the loaded `skills` array. A bug report is treated as a new request: the
stale ledger task was **not** inherited (`task: null`).

### 4. Follow-up retains the active task

Session `ses_idfa_route_followup`, two prompts in the same session:

```
seq=4  'What is the current task?'  -> task=P00-04, skills=[idfa-task-handoff], graph=ledger
seq=12 'Continue from there.'       -> task=P00-04, skills=[idfa-task-handoff], graph=graph
```

`Continue` kept the task and consulted the graph; only one skill was loaded.

A follow-up hardening changed task memory from a global plugin key to a
**session-scoped** key (`session:<sessionID>:activeTask`), so a fresh session
reads the live ledger rather than another session's stale task. Acceptance
re-test in a brand-new session after the ledger moved to `P00-03`:

```
ses_idfa_fresh_continue
seq=4  'Continue from there.'        -> task=P00-03, skills=[idfa-task-handoff], graph=graph
seq=12 'Continue again from there.'  -> task=P00-03, skills=[idfa-task-handoff], graph=cache
```

This is the requested acceptance test: reopen OpenCode in this repository,
type `continue`, and the agent identifies the live task, consults the graph and
loads the handoff skill without special wording.

### 5. Cold vs warm routing latency (observed, not estimated)

Read from the plugin's `lastRouting` value in `kv`:

| Run | Graph state | Latency | Context returned |
|---|---|---|---|
| `rt12` (new query) | `graph` (cold CLI lookup) | 2,757 ms | 365 bytes |
| `rt13` (same query) | `cache` (warm) | 185 ms | 365 bytes |
| `rt9` (warm forensic query) | `cache` | 182 ms | 375 bytes |
| `rt5` status-equivalent | `ledger` | 327 ms | 258 bytes |

Token usage was not available for these admission records, so output size is
reported instead. The cache key includes worktree path, graph mtime/size,
`git status --porcelain=v1` hash, derived query and active task, so uncommitted
source changes invalidate it.

### 6. Restart and model-change persistence

The hook selected `idfa-task-handoff` with task `P00-04` from three separate
launches/models (`console-google/gemini-4-neon`, `google/gemini-2.5-flash-lite`,
`github-copilot/auto`) and the `activeTask` value persisted in plugin storage.
`opencode plugin list` after restarts still reported the single local plugin.

## Limitations (observed, not hidden)

- Several headless `opencode run` calls stalled **after** prompt admission while
  waiting for the selected model (the local `freellmapi` proxy on 127.0.0.1:31415
  was unreachable; Google and Copilot runs also stalled). No model answer was
  used as evidence. Routing was verified from the admitted-prompt records and
  the hook's own `lastRouting` value, which are written before model dispatch.
- No native GUI visual test was needed for this developer-tooling change.
- The derived context is intentionally small and is a navigation hint; source
  confirmation remains the agent's responsibility.
- The Graphify CLI emits a stale-global-skill warning on stderr because the
  machine-level 0.9.104 skill cannot auto-refresh. The hook ignores stderr and
  exits 0; the repo-local skill overrides it. This is not an app dependency.
- Full graph rebuilds are deliberately not part of the prompt path; if
  `graphify-out/graph.json` is deleted, the hook reports `graph missing` once
  and continues with targeted source search (verified in the rule test).

## Diagnostic if routing stops working

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\idfa_route_check.ps1
node scripts\idfa_route_test.mjs
```

Check that `opencode plugin list` shows exactly one `idfa-router` entry and that
`opencode.json` has no duplicate `plugins` entry for it.

## Commit

Recorded in `docs/OPENCODE_WORKFLOW.md` after the tooling commit.
