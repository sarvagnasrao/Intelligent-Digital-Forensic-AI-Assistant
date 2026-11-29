---
name: Graphify codebase map (IDFA)
description: Use for codebase orientation, finding components/symbols, or understanding relationships before broad source searches in IDFA. This is the developer's code map, not the investigator's relationship graph.
metadata:
  opencode/autoinvoke: true
---

## Procedure
1. Prefer the existing local graph: `graphify-out/graph.json`. Query a few code concepts, not raw user text or case content.
2. Use bounded CLI calls with an argument array (never shell string interpolation):
   ```powershell
   graphify query "evidence hash examination" --graph graphify-out/graph.json --budget 700 --depth 2
   graphify explain "AuthService" --graph graphify-out/graph.json
   graphify path "evidence_page.py" "worker_auth.py" --graph graphify-out/graph.json
   ```
   Bound time (about 4 s) and output; raise the budget only when necessary.
3. Treat returned edges as navigation hints. Confirm every important conclusion in source before acting.
4. For a missing, stale or timed-out graph, report that state once, use targeted source search, and continue.
5. `graphify-out/` is refreshed by the lead after a meaningful group of code changes; do not rebuild it on the per-prompt path. `.graphifyignore` excludes evidence, databases, secrets, caches and generated artifacts.

## Cheapest verification
Check `graphify-out/graph.json` exists, then one bounded `graphify query` for the relevant symbol. For a status-only request, read `PROJECT_STATE.yaml` instead of running a query.

## Stay unloaded when
The task is about an actual case's entities/relationships or the application's own knowledge graph — that is IDFA functionality, not this developer map.
