// Project-local, per-prompt routing for IDFA.
// Uses only local rules + one bounded Graphify CLI lookup; no second LLM call.
// Discovery via .opencode/plugins/ is the single registration path (no config entry).
import { writeFileSync, mkdirSync, existsSync } from "node:fs"
import path from "node:path"
import { pathToFileURL } from "node:url"
import { Plugin } from "@opencode/plugin"
import {
  STATUS_TEST, CONTINUE_TEST, NEW_WORK_TEST, NO_TOOLS_TEST, RECURSION_TEST,
  sha, readLedger, gitStatusHash, graphStat, derive, graphLookup, compactGraph,
} from "./routing.js"

const TRACE = process.env.IDFA_ROUTER_TRACE === "1"

export default Plugin.define({
  id: "idfa-router",
  setup(ctx) {
    const directory = ctx.location.directory
    if (!directory) return

    ctx.session.hook("prompt", async (event) => {
      const text = event.prompt.text ?? ""
      if (!text.trim()) return
      if (RECURSION_TEST.test(text) || event.metadata?.source === "idfa-router") return

      const started = Date.now()
      const explicit = text.match(/\bP\d{2}-\d{2}\b/)?.[0] ?? null
      const isStatus = STATUS_TEST.test(text)
      const isContinue = CONTINUE_TEST.test(text)
      const isNewWork = NEW_WORK_TEST.test(text)
      const readOnly = NO_TOOLS_TEST.test(text)

      // Continue/status inherit context from THIS session. A fresh session
      // uses the live ledger instead of another session's stale task.
      // An explicit task ID always wins; a new request does not inherit.
      const sessionID = event.sessionID ?? "unknown"
      const sessionKey = `session:${sessionID}:activeTask`
      const previous = await ctx.storage.get(sessionKey)
      const ledger = readLedger(directory)
      const inherited = explicit ?? previous ?? ledger.task ?? null
      const activeTask = isStatus || isContinue || !isNewWork ? inherited : (explicit ?? null)

      const resolved = derive(text, explicit, isStatus, isContinue)
      const existing = Array.isArray(event.prompt.skills) ? event.prompt.skills : []
      const selected = [...existing]
      const seen = new Set(selected.map((skill) => skill?.id).filter(Boolean))
      for (const id of resolved.skills) {
        if (!seen.has(id)) {
          seen.add(id)
          selected.push({ id }) // PromptInput.SkillAttachment requires only id
        }
      }
      event.prompt.skills = selected

      const graphPath = path.join(directory, "graphify-out", "graph.json")
      const contextFile = path.join(directory, ".opencode", "cache", "router", `${sha([
        path.resolve(directory), graphStat(graphPath), gitStatusHash(directory),
        resolved.query, activeTask ?? "",
      ].join("|"))}.md`)
      let graphState = "skipped(read-only)"
      let context = ""

      if (isStatus) {
        // Cheap: reuse a stored derived snippet when present; always read live ledger.
        const cached = await ctx.storage.get(`cache:${activeTask ?? "overview"}`)
        context = [
          "<!-- IDFA router: derived only; no raw prompt text -->",
          `- ledger active task: ${ledger.task ?? "unknown"}`,
          `- next eligible: ${ledger.next ?? "unknown"}`,
          `- head: ${ledger.head ?? "unknown"}`,
          ...(cached?.context ? [String(cached.context)] : []),
          "Read docs/verification/<TASK-ID>.md before acting; do not change the ledger for status-only requests.",
        ].join("\n")
        graphState = cached ? "cached" : "ledger"
      } else if (!readOnly) {
        const cacheKey = path.basename(contextFile, ".md")
        const cached = await ctx.storage.get(`cache:${cacheKey}`)
        if (cached?.context && existsSync(contextFile)) {
          context = cached.context
          graphState = "cache"
        } else {
          const result = graphLookup(directory, resolved.query)
          const paths = compactGraph(result.output)
          context = [
            "<!-- IDFA router: derived only; no raw prompt text -->",
            `- task: ${activeTask ?? "unresolved"}`,
            `- graphify: ${result.ok ? "ok" : result.reason}`,
            ...(paths.length ? ["Graph navigation hints (inferred; confirm in source):", ...paths] : ["Use targeted source search; graph has no compact result."]),
            "Confirm important conclusions in source.",
          ].join("\n")
          graphState = result.ok ? "graph" : result.reason
          mkdirSync(path.dirname(contextFile), { recursive: true })
          writeFileSync(contextFile, context, "utf8")
          await ctx.storage.set(`cache:${cacheKey}`, { context, at: Date.now() })
          const uri = pathToFileURL(contextFile).href
          event.prompt.files ??= []
          if (!event.prompt.files.some((file) => file.uri === uri)) event.prompt.files.push({ uri })
        }
      }

      event.metadata = {
        ...event.metadata,
        source: "idfa-router",
        "idfa-router": { task: activeTask, skills: selected.map((skill) => skill.id), query: resolved.query, graph: graphState },
      }
      if (activeTask) await ctx.storage.set(sessionKey, activeTask)
      await ctx.storage.set("lastRouting", {
        at: new Date().toISOString(), task: activeTask,
        skills: selected.map((skill) => skill.id), query: resolved.query, graph: graphState,
        outputBytes: Buffer.byteLength(context), latencyMs: Date.now() - started,
      })
      if (TRACE) console.log(`[IDFA-ROUTER] task=${activeTask} skills=${selected.map((s) => s.id).join(",")} graph=${graphState} ms=${Date.now() - started}`)
    })
  },
})
