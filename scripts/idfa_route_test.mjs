// Deterministic check of the local routing rules and one bounded Graphify lookup.
// No model call, no prompt text written to disk, no ledger changes.
import assert from "node:assert/strict"
import { mkdtempSync } from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"
import {
  STATUS_TEST, CONTINUE_TEST, NEW_WORK_TEST, NO_TOOLS_TEST, RECURSION_TEST,
  readLedger, derive, graphLookup, compactGraph, gitStatusHash,
} from "../.opencode/plugins/idfa-router/routing.js"

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
let checks = 0
const ok = (condition, label) => { assert.ok(condition, label); checks++ }

const ledger = readLedger(root)
ok(ledger.task && /^P\d{2}-\d{2}$/.test(ledger.task), `ledger live task: ${ledger.task}`)
ok(ledger.head && ledger.head !== "9ff5fb9f5123fa77fce7980684097f90c2db75ae", `ledger live head (not baseline): ${ledger.head}`)

const cases = [
  { prompt: "Why does the app hang when I close the examination window?", expect: ["idfa-desktop-qa", "idfa-debug-tests"], absent: ["idfa-search-grounding"] },
  { prompt: "The copied split image fails verification on the second segment.", expect: ["idfa-forensic-integrity"], absent: ["idfa-search-grounding"] },
  { prompt: "The answer cites the wrong document. Find where the citation changes.", expect: ["idfa-search-grounding"], absent: ["idfa-forensic-integrity"] },
  { prompt: "Double-clicking Start IDFA opens twice.", expect: ["idfa-windows-launch"], absent: ["idfa-storage-recovery"] },
  { prompt: "What is the current task?", expect: ["idfa-task-handoff"], absent: ["idfa-desktop-qa"] },
  { prompt: "Continue from there.", expect: ["idfa-task-handoff"], absent: ["idfa-search-grounding"] },
]
for (const testCase of cases) {
  const isStatus = STATUS_TEST.test(testCase.prompt)
  const isContinue = CONTINUE_TEST.test(testCase.prompt)
  const explicit = testCase.prompt.match(/\bP\d{2}-\d{2}\b/)?.[0] ?? null
  const result = derive(testCase.prompt, explicit, isStatus, isContinue)
  for (const id of testCase.expect) ok(result.skills.includes(id), `${testCase.prompt} -> ${id}`)
  for (const id of testCase.absent) ok(!result.skills.includes(id), `${testCase.prompt} !-> ${id}`)
  ok(result.query.length > 0 && result.query.length <= 300, `bounded derived query: ${result.query.length}`)
}

ok(NEW_WORK_TEST.test("Fix the copied split image"), "new work detected")
ok(NEW_WORK_TEST.test("The copied split image fails verification"), "bug report is new work, not an inherited task")
ok(!NEW_WORK_TEST.test("What is the current task?"), "status is not new work")
ok(!CONTINUE_TEST.test("What is the current task?"), "status is not continue")
ok(NO_TOOLS_TEST.test("Plain text only, do not use tools"), "read-only request detected")
ok(RECURSION_TEST.test("[IDFA-ROUTER] internal message"), "recursion guard")

const lookup = graphLookup(root, "evidence hash examination")
ok(lookup.ok, `bounded graph lookup: ${lookup.reason}`)
const paths = compactGraph(lookup.output)
ok(paths.length > 0 && paths.length <= 6, `compact graph paths: ${paths.length}`)
ok(paths.some((entry) => entry.startsWith("- app/")), `repo-relative source hint: ${paths.join(", ")}`)

const emptyWorktree = mkdtempSync(path.join(tmpdir(), "idfa-route-"))
ok(graphLookup(emptyWorktree, "anything").reason === "graph missing", "missing graph falls back cleanly")
const dirtyHash = gitStatusHash(root)
ok(dirtyHash === "no-git" || /^[0-9a-f]{16}$/.test(dirtyHash), `dirty worktree accounted for in cache key: ${dirtyHash}`)

console.log(`idfa route rules: ${checks} checks passed`)
console.log(`ledger: task=${ledger.task} head=${ledger.head} next=${ledger.next}`)
console.log(`graph: ${lookup.reason}, ${paths.length} compact paths (e.g. ${paths[0]})`)
