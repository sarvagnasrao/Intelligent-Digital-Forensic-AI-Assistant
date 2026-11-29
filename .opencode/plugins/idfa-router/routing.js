// Pure routing rules for the IDFA project plugin. No OpenCode SDK import so
// they can be exercised directly by scripts/idfa_route_test.mjs.
import { execFileSync } from "node:child_process"
import { createHash } from "node:crypto"
import fs from "node:fs"
import path from "node:path"

export const CONCEPTS = [
  { skills: ["idfa-forensic-integrity"], query: "evidence hash segmented image examination artifact custody", test: /\b(evidence|hash|sha256|md5|image|\.00[1-9]|e01|segment|examin|artifact|custody|registr)\b/i },
  { skills: ["idfa-worker-access"], query: "worker authentication registered evidence access case isolation token 401 403", test: /\b(worker|auth|token|401|403|permission|privacy|cloud|endpoint|api|service call)\b/i },
  { skills: ["idfa-storage-recovery"], query: "sqlite sqlalchemy alembic database backup restore restart persistence transaction", test: /\b(sqlite|sqlalchemy|alembic|database|db|migration|backup|restore|restart|persist|transaction)\b/i },
  { skills: ["idfa-search-grounding"], query: "fts5 qdrant hybrid retrieval rrf ollama citation grounding search answer", test: /\b(search|fts|qdrant|semantic|hybrid|rrf|retriev|ollama|citation|answer|question|ground)\b/i },
  { skills: ["idfa-desktop-qa"], query: "pyside6 window dialog button signal slot service visible result layout freeze", test: /\b(gui|window|dialog|button|click|layout|screen|freeze|hang|ui|widget|close)\b/i },
  { skills: ["idfa-windows-launch"], query: "start_idfa launcher service readiness duplicate launch occupied port shutdown", test: /\b(launch|start idfa|start_idfa|shortcut|service|port|shutdown|duplicate|double.click|\.bat)\b/i },
  { skills: ["idfa-debug-tests"], query: "failing test exception traceback timeout flaky reproduction teardown", test: /\b(error|exception|fail|fails|failing|hang|stuck|timeout|flaky|traceback|broken|crash|debug)\b/i },
  { skills: ["idfa-task-handoff"], query: "active task verification record next action acceptance blocker", test: /\b(continue|current task|next task|handoff|status|what is the task|ready|blocker|acceptance)\b/i },
]

export const STATUS_TEST = /\b(current task|what is the task|task status|status only|show status|where are we)\b/i
export const CONTINUE_TEST = /\b(continue|carry on|resume|go on|next step|from there|where were we)\b/i
export const NEW_WORK_TEST = /\b(new task|implement|fix|add|repair|change|build|investigate|debug|why does|find where|fails|failed|error|wrong|broken|hang|crash)\b/i
export const NO_TOOLS_TEST = /\b(do not use tools|no tools|without tools|plain text only|stop tools|do not write|don't write|read.only|plan only|no side effects)\b/i
export const RECURSION_TEST = /^\s*\[IDFA-ROUTER\]/

export const sha = (value) => createHash("sha256").update(value).digest("hex").slice(0, 16)

export function readLedger(directory) {
  const ledger = path.join(directory, "PROJECT_STATE.yaml")
  if (!fs.existsSync(ledger)) return { task: null, status: "ledger missing" }
  // Only the `current:` block is live. `baseline:` holds a historical audit SHA.
  const fields = {}
  let inCurrent = false
  for (const line of fs.readFileSync(ledger, "utf8").split(/\r?\n/)) {
    if (/^\S/.test(line)) {
      inCurrent = line.startsWith("current:")
      continue
    }
    if (!inCurrent) continue
    const match = line.match(/^  (active_task|head|next_eligible_task):\s*(.+?)\s*$/)
    if (match) fields[match[1]] = match[2].replace(/^['"]|['"]$/g, "")
  }
  return { task: fields.active_task ?? null, head: fields.head ?? null, next: fields.next_eligible_task ?? null, status: "ledger current" }
}

export function gitStatusHash(directory) {
  try {
    const out = execFileSync("git", ["status", "--porcelain=v1"], {
      cwd: directory, timeout: 1500, maxBuffer: 20000, encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    })
    return sha(out)
  } catch {
    return "no-git"
  }
}

export function graphStat(graphPath) {
  try {
    const stat = fs.statSync(graphPath)
    return `${stat.mtimeMs}:${stat.size}`
  } catch {
    return "missing"
  }
}

export function derive(text, explicitId, isStatus, isContinue) {
  const matched = []
  const queryTerms = new Set()
  for (const concept of CONCEPTS) {
    if (concept.test.test(text)) {
      matched.push(...concept.skills)
      for (const term of concept.query.split(" ")) queryTerms.add(term)
    }
  }
  if (isStatus || isContinue) matched.push("idfa-task-handoff")
  if (explicitId) queryTerms.add(explicitId)
  const skills = [...new Set(matched)].slice(0, 3)
  return { skills, query: [...queryTerms].join(" ").slice(0, 300) || "project overview" }
}

export function graphLookup(directory, query) {
  const graphPath = path.join(directory, "graphify-out", "graph.json")
  if (!fs.existsSync(graphPath)) return { ok: false, reason: "graph missing", output: "" }
  try {
    const output = execFileSync("graphify", [
      "query", query, "--graph", graphPath, "--budget", "700", "--depth", "2",
    ], {
      cwd: directory, timeout: 4000, maxBuffer: 16000, encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    })
    return { ok: true, reason: "graph", output }
  } catch (error) {
    const reason = error?.killed || error?.code === "ETIMEDOUT" ? "graph query timeout"
      : error?.status === 4 ? "graph no matches"
      : "graph query failed"
    return { ok: false, reason, output: error?.stdout ?? "" }
  }
}

export function compactGraph(output, limit = 6) {
  const seen = new Set()
  const lines = []
  for (const line of output.split(/\r?\n/)) {
    const match = line.match(/\[src=([^\] ]+)/)
    if (!match || seen.has(match[1])) continue
    seen.add(match[1])
    lines.push(`- ${match[1]}`)
    if (lines.length >= limit) break
  }
  return lines
}
