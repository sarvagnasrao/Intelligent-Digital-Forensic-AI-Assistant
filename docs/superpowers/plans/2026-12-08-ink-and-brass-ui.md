# Ink and Brass Interface Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the IDFA case screens to match the approved v3 mockup: a rail and top bar, a time spine, a link map, claim checking and a chain of proof.

**Architecture:** The existing services, pages and page keys stay. New read-only queries go into the existing service classes, pure logic (time bins, claim splitting, map layout) goes into small modules without Qt, and two widgets are painted with `QPainter`. Pages are rearranged one stage at a time so the app works after every task.

**Tech Stack:** Python 3.12, PySide6, SQLAlchemy/SQLite, FastAPI worker, pytest (offscreen Qt).

**Spec:** `docs/superpowers/specs/2026-12-08-ink-and-brass-ui-design.md`. Mockup: `docs/design/gui-v3.html` (`#home`, `#files`, `#ask`, `#proof`), PNGs `docs/design/v3-*.png`. Read both with this plan. Where this plan and the spec disagree, the spec wins.

## Global Constraints

- No new dependencies. No database migration. Local commits only, nothing pushed. Never change git config.
- PySide6 on Windows 10. Fonts: Bahnschrift (headings, large numbers), Segoe UI (body), Consolas (hashes, identifiers, file content). Sentence case. Radius 8 px controls, 12 px panels. No drop shadows or gradients except the next-step card.
- The GUI reaches data only through the service classes.
- Case page keys do not change: `overview`, `evidence`, `examination`, `artifacts`, `ai`, `entities`, `findings`, `reports`, `audit`.
- Threads follow `app/ui/qt_threads.py` (`track()` and `shutdown()`). Times are shown in local time using `app/util/time.py`.
- Colour never carries meaning alone. A green seal never appears for unverified evidence. AI text never looks like established fact. A time filter never hides undated files without saying so. No existing action becomes unreachable.
- Evidence text, file names and identifier values are untrusted: show them as plain text (`Qt.TextFormat.PlainText` or `html.escape`), never as markup.
- Python files under `app/` use CRLF line endings; keep them (do not use `sed -i`).
- Test (one file per process, from the repo root; the full suite in one process hangs):
  `PYTHONDONTWRITEBYTECODE=1 timeout -k 5 90 python -m pytest -q -p no:cacheprovider --tb=short <file>`
- Lint: `python -m ruff check --no-cache <changed files>` adds no warnings compared with HEAD.
- These test files already fail before this work; do not count them: `test_aurora_expanded`, `test_aurora_fiction`, `test_bulk_evidence_intake`, `test_mac_format_lead_e2e`, `test_mapped_ipv6_lead_e2e`, `test_multiformat_adversarial_benchmark`, `test_progressive_progress_commit_failure`, `test_qt_shutdown`, `test_tab_phone_lead_e2e`, `test_timestamp_phone_coverage_isolated`.
- Commit after each task: `git add <task files>` then
  `git -c user.name="Sarvagna S Rao" -c user.email="78578833+sarvagnasrao@users.noreply.github.com" commit -q -m "<message>" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`
- Run `graphify update .` after each task's code changes.
- After each stage, screenshot the real app (offscreen render) and compare with the mockup, including an empty case and the light theme.
- Test credentials come from the test fixtures; never write one into a file or message.

## Review Focus

1. Hostile or very long names and values (`<img src=x>`, `a&b`, 300-character paths): shown literally and elided, never rendered, never widening the window. Pinned in Tasks 6, 10, 15, 16.
2. An e-mail address, path or quote typed into the command box (`a.b@c.com`, `C:\x\y`, `"unclosed`): results or a plain message, never a database error. Pinned in Task 6.
3. Switching case while the spine or map is still loading: the old case's data never appears in the new one. Pinned in Task 12.
4. A read-only user: "Add to finding" and "Save checked claims" are refused with a plain message and nothing is written. Pinned in Tasks 7 and 10.
5. Outlier timestamps (1601, 1970, 2099) beside real ones: no crash and never more bars than pixels. Pinned in Task 12.

## File map

| New file | Holds |
|---|---|
| `app/ui/case_rail.py` | the 80 px rail |
| `app/ui/case_topbar.py` | the 52 px top bar, seal chip, AI chip |
| `app/artifacts/filters.py` | `TimeFilter`, `IdentifierFilter`, search headline |
| `app/ui/add_to_finding.py` | "Add to finding" dialog |
| `app/ai/claims.py` | claim splitting and "Ask next" templates |
| `app/ui/claim_view.py` | ticked answer and source cards |
| `app/artifacts/timeline_bins.py` | pure time binning |
| `app/ui/time_spine.py` | painted spine |
| `app/ui/case_loader.py` | off-thread read with stale-result dropping |
| `app/ui/link_map.py` | painted map |
| `app/ui/pages/board_page.py` | the Board |
| `app/ui/proof_chain.py` | chain-of-proof column |

## Shared test fixture

Task 2 adds a `case_factory` fixture to `tests/conftest.py`; later tasks use it.

```python
factory = case_factory()          # a case with an admin investigator in a temp database
factory.session, factory.case, factory.user
factory.evidence(name="disk.E01", status=None, stored=True) -> Evidence   # stored=True writes a real file
factory.artifact(evidence, name, text="", created=None, modified=None, job=None) -> Artifact
factory.entity(artifact, entity_type, value, start=None, end=None) -> Entity
factory.relationship(left: Entity, right: Entity, status="pending", score=1.0) -> EntityRelationship
```

---

# Stage 1: palette, type and frame

### Task 1: Palette, type and shape

**Files:**
- Modify: `app/ui/theme/palettes.py` (`DARK`, `LIGHT`), `app/ui/theme/tokens.py` (`Radius`, `Typography`), `app/ui/theme/professional.qss`
- Test: `tests/test_theme.py`

**Interfaces:**
- Produces: new `Palette` fields `rail`, `spine`, `brass`, `brass_tint`, `file`, `entity`, `good`, `bad`, `faint`, `seal_border`, `seal_bg` (tokens `@rail`, `@brass-tint`, ...). `Typography.HEADING_FAMILY = "Bahnschrift"`, `Typography.MONO_FAMILY = "Consolas"`. `Radius.MD = 8`, `Radius.XL = 12`. QSS object names `Panel`, `Headline`, `Mono`.

- [ ] **Step 1: Write the failing test**

```python
def test_dark_palette_is_ink_and_brass():
    from app.ui.theme.palettes import DARK
    assert (DARK.bg_primary, DARK.bg_secondary, DARK.bg_tertiary) == ("#10141c", "#171d28", "#1f2735")
    assert (DARK.rail, DARK.spine, DARK.border_default) == ("#0b0f16", "#0d1118", "#2b3547")
    assert (DARK.text_primary, DARK.text_secondary, DARK.faint) == ("#e9edf4", "#8e9bb0", "#5c687d")
    assert (DARK.brass, DARK.brass_tint, DARK.accent) == ("#e0ad5b", "#2c2519", "#e0ad5b")
    assert (DARK.file, DARK.entity, DARK.good, DARK.bad) == ("#63c1bd", "#a99bec", "#7fca97", "#ee7d72")
    assert (DARK.seal_border, DARK.seal_bg) == ("#2f5741", "#14261d")

def test_light_palette_roles():
    from app.ui.theme.palettes import LIGHT
    assert (LIGHT.bg_primary, LIGHT.bg_secondary, LIGHT.bg_tertiary) == ("#f4f6f9", "#ffffff", "#eaeef4")
    assert (LIGHT.border_default, LIGHT.text_primary, LIGHT.text_secondary, LIGHT.accent) == (
        "#d3dae5", "#171d28", "#556278", "#8a5a12")

def test_readable_text_roles_meet_contrast():
    # WCAG ratio >= 4.5 for text_primary, text_secondary, text_muted, text_hint on bg_primary
    # and bg_secondary, and on_accent on accent, in both palettes. faint is exempt.
```

- [ ] **Step 2:** Run `tests/test_theme.py`. Expected: FAIL (no field `rail`).
- [ ] **Step 3:** Add the fields and values. Every remaining existing field is remapped to these roles (accent family to brass, `on_accent` and `text_inverse` to the window background in dark and white in light, success/error to good/bad). Replace hard-coded blues in QSS and `ChatModelCombo.showPopup` with tokens.
- [ ] **Step 4:** Run `tests/test_theme.py`, `tests/test_data_folder_layout_isolated.py`, `tests/test_entities_status_compact_isolated.py`. Expected: PASS.
- [ ] **Step 5:** Commit `style: ink and brass palette and type`.

### Task 2: Evidence hash state and seal query

**Files:**
- Modify: `app/evidence/service.py`, `tests/conftest.py` (add `case_factory`)
- Create: `tests/test_evidence_seal.py`

**Interfaces:**
- Produces in `app/evidence/service.py`:
  - `class HashState(str, Enum)`: `NONE`, `MISSING`, `MISMATCH`, `UNVERIFIED`, `MATCHES`
  - `@dataclass(frozen=True) class SealState: state: HashState; unverified: int; oldest_verified: datetime | None` with properties `text: str` and `tone: Literal["good", "bad", "neutral"]`
  - `EvidenceService.hash_state(evidence: Evidence) -> HashState`
  - `EvidenceService.seal_state(case_id: int) -> SealState`

- [ ] **Step 1: Write the failing tests** (one per rule, first match wins)

```python
# no evidence                        -> NONE, "No evidence yet", "neutral"
# stored file deleted                -> MISSING, "Evidence file missing", "bad"
# segmented image, middle part gone  -> MISSING
# segmented image, last part gone (parts sum < size_bytes) -> MISSING
# status INTEGRITY_FAILED, or a reference hash with match_result False -> MISMATCH, "Hash mismatch"
# two items never verified, one verified -> UNVERIFIED, "2 items not verified"
# one never verified                 -> "1 item not verified"
# all reference rows verified        -> MATCHES, "Evidence hash matches", "good", oldest_verified is the earlier time
# registered without verification (reference row, verified_at None) -> never MATCHES
# removed evidence is ignored; missing beats mismatch
```

- [ ] **Step 2:** Run the file. Expected: FAIL (`seal_state` undefined).
- [ ] **Step 3:** Implement. Presence check: call `_split_image_parts` directly (not `stored_parts`, which swallows the error); `FileNotFoundError`, or `size_bytes > 0` with part sizes summing below it, means missing. Use stat only, never re-hash.
- [ ] **Step 4:** Run it. Expected: PASS.
- [ ] **Step 5:** Commit `feat: evidence hash state for the case seal`.

### Task 3: Case rail

**Files:**
- Create: `app/ui/case_rail.py`
- Modify: `app/ui/main_window.py` (`CaseShell`, `_CASE_PAGES`; remove `_CASE_GROUPS`, `_CaseNavDelegate`), `app/ui/pages/entities_timeline_page.py` ("Back to board" button)
- Test: rewrite `tests/test_case_grouped_navigation.py` for the rail, delete `tests/test_case_sidebar_hierarchy_isolated.py` once its replacement is in it; update `tests/test_demo_offscreen_rehearsal.py` if it names the old sidebar; run `tests/test_entities_page.py` for the new button

**Interfaces:**
- Produces: `RAIL_ITEMS: tuple[tuple[str, str], ...]` = `(("overview","Board"), ("evidence","Evidence"), ("examination","Examine"), ("artifacts","Files"), ("ai","Ask AI"), ("findings","Findings"), ("reports","Report"), ("audit","History"))`
- `class CaseRail(QFrame)`: signals `page_requested(str)`, `cases_requested()`, `settings_requested()`, `about_requested()`, `logout_requested()`, `notifications_requested()`; methods `set_current(key: str)`, `set_next_step(key: str | None)`, `set_user(name: str)`, `button(key: str) -> QToolButton`
- `rail_key(page_key: str) -> str` returns `"overview"` for `"entities"`, otherwise the key.

- [ ] **Step 1: Write the failing tests**

```python
# rail has exactly the 8 RAIL_ITEMS labels, in order, each button focusable with an accessible name
# clicking each button shows the matching page in shell.pages_stack
# show_page_by_key("entities") shows entities and rail.button("overview").isChecked()
# the entities page "Back to board" button returns to overview
# the "ID" mark emits cases_requested -> shell.back_requested
# set_next_step("evidence") marks only Evidence, and its accessible description says "next step"
# set_next_step("entities") marks Board
# foot buttons: user name, sign out, Settings, About, notifications are present and each reaches
#   the same handler the global header uses
# shell.set_sidebar_collapsed(True) is accepted and does nothing
```

- [ ] **Step 2:** Run. Expected: FAIL (no module `app.ui.case_rail`).
- [ ] **Step 3:** Implement. The shell becomes a fixed-width rail beside a column (top bar, `pages_stack`); no splitter. Route foot signals through `NavigationController` to the existing settings, about, logout and notification code. `set_next_step` is fed from `get_case_overview(case_id)["next_action"]["key"]` in `set_case_context` and in `show_page_by_key`. Keep the quick-switcher routes working.
- [ ] **Step 4:** Run the rail tests, `tests/test_sidebar_navigation.py`, `tests/test_demo_offscreen_rehearsal.py`. Expected: PASS.
- [ ] **Step 5:** Commit `feat: case rail replaces the grouped sidebar`.

### Task 4: Top bar, command box and AI chip

**Files:**
- Create: `app/ui/case_topbar.py`, `tests/test_case_topbar.py`
- Modify: `app/ui/main_window.py` (use it instead of `CaseHeaderBar`; quick switcher), `app/ui/quick_switcher.py`, `app/ui/pages/ai_analysis_page.py` (emit chip state), `app/ui/header_bar.py` (only if its Ctrl+K fires inside the case shell)
- Test: `tests/test_gui_quick_switcher.py`, `tests/test_gui_polish.py` (point the elision check at the new bar)

**Interfaces:**
- Consumes: `SealState` (Task 2).
- Produces:
  - `@dataclass(frozen=True) class AIChipState: text: str; tone: Literal["brass", "good", "neutral", "bad"]`
  - `ai_chip_state(provider: str | None, ollama_ok: bool | None, model_available: bool | None) -> AIChipState`
  - `class CaseTopBar(QFrame)`: signals `command_requested()`, `seal_activated()`, `edit_case_requested()`; methods `set_case_context(case_id, title, status, priority, investigator)`, `set_seal(SealState)`, `set_ai_state(AIChipState)`
  - `AIAnalysisPage.ai_state_changed = Signal(object)`
  - `QuickSwitcher(entries, parent, search_prefix: bool = False)`; its route for the text entry is `"search:<typed text>"`
  - `CaseShell.search_case(query: str)`: opens Files with the query and runs it

- [ ] **Step 1: Write the failing tests**

```python
# ai_chip_state("openai", None, None).text == "Cloud AI on" and tone == "brass"
# ai_chip_state("ollama", True, True).text == "Local AI ready"
# ai_chip_state("ollama", True, False) and ("ollama", False, None) -> "Local AI unavailable"
# ai_chip_state("ollama", None, None).text == "Checking"
# seal chip shows SealState.text; tooltip says it reports the last verification, not current contents,
#   and includes the oldest verification time when MATCHES
# selecting the seal shows the evidence page
# title menu lists status, priority, investigator and "Edit case"
# a 300-character title elides inside a 760 px bar
# QuickSwitcher(search_prefix=True): typing "zzz" leaves one row "Search this case for “zzz”",
#   selected_route() == "search:zzz"; empty text shows no search row
# Ctrl+K in a visible case shell opens the switcher; on global screens it focuses the case search as before
# Ctrl+Shift+P still opens the switcher
# changing the AI page's model selection updates the chip
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Parent each Ctrl+K `QShortcut` to its own bar so only the visible shell's fires. Before the AI page has a selection, use the configured default; start the page's status check from `set_case_context` so the chip leaves "Checking". Refresh the seal on case open, page change, and after evidence verify or removal.
- [ ] **Step 4:** Run `tests/test_case_topbar.py`, `tests/test_gui_quick_switcher.py`, `tests/test_gui_polish.py`, `tests/test_ai_status_truth_isolated.py`, `tests/test_ai_model_selector_isolated.py`. Expected: PASS.
- [ ] **Step 5:** Screenshot a case, an empty case and light theme at 1366x728 and 1000x700; compare with `v3-1-board.png`. Commit `feat: case top bar with evidence seal and AI chip`.

---

# Stage 2: Files

### Task 5: Identifier filter and truthful headline

**Files:**
- Create: `app/artifacts/filters.py`, `tests/test_search_headline.py`
- Modify: `app/artifacts/service.py` (`SearchService`)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class IdentifierFilter: entity_type: EntityType; normalized_value: str; display: str`
  - `SearchService.artifact_ids_for_identifier(case_id: int, identifier: IdentifierFilter) -> set[int]` (stored entities, active evidence only)
  - `SearchService.list_case_artifacts(..., identifier: IdentifierFilter | None = None)`
  - `SearchService.last_capped: bool`, set by every search call
  - `headline(count: int, *, query: str, mode: str, identifier: IdentifierFilter | None, capped: bool, regex: bool) -> str` (`mode` is `"Keyword"`, `"Semantic"` or `"Hybrid"`)

- [ ] **Step 1: Write the failing tests**

```python
# identifier "x@y.com" stored on 2 files; a third mentions it in text with no entity -> list returns the 2
# a removed evidence item's files are excluded
# headline(3, query="", identifier=x) == "3 files mention x@y.com"
# headline(3, query="x", mode="Keyword", capped=False, regex=False) == "3 files mention x"
# headline(50, query="x", mode="Keyword", capped=True) == "50 results shown"
# headline(4, query="x", mode="Semantic") == "4 results shown"
# headline(4, query="x", mode="Hybrid", capped=False) == "4 results for x"
# headline(4, query="x+", mode="Keyword", capped=False, regex=True) == "4 results for x+"
# headline(7, query="", identifier=None) == "7 files in this case"
# singular: "1 file mentions x", "1 result for x", "1 file in this case"
# keyword with 60 matches -> last_capped True; with 3 -> False
# regex over more than REGEX_SCAN_LIMIT rows -> last_capped True
```

Pass unused arguments as `identifier=None, capped=False, regex=False` in the real test.

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. `capped` is true when a result list reaches its limit before any later filtering. With a query and an identifier together, filter the results by the id set.
- [ ] **Step 4:** Run this file, `tests/test_search.py`, `tests/test_trust_search.py`, `tests/test_search_evidence_filter.py`. Expected: PASS.
- [ ] **Step 5:** Commit `feat: identifier filter and truthful result headline`.

### Task 6: Files page layout

**Files:**
- Modify: `app/ui/pages/artifacts_search_page.py` (`ArtifactsSearchPage._setup_layout`, `ArtifactDetailPane`, `ArtifactTableModel`)
- Test: `tests/test_artifacts_search_usability.py`, new `tests/test_files_page_layout.py`

**Interfaces:**
- Consumes: Task 5; `CaseShell.search_case`.
- Produces: `ArtifactsSearchPage.run_query(query: str)`, `show_identifier(identifier: IdentifierFilter)`, `show_artifact(db_id: int)`; `ArtifactDetailPane.add_to_finding_requested = Signal(object)` (list of artifact db ids), `also_here_requested = Signal(object)` (`IdentifierFilter`).

- [ ] **Step 1: Write the failing tests**

```python
# mode buttons read "Exact words", "By meaning", "Both" and map to Keyword, Semantic, Hybrid
# headline label equals headline(...) after a search, and "N files in this case" with no query
# filter chips exist: type, evidence, content, regex, date range, identifier; regex disabled for "By meaning"
# result row shows name, snippet and local time; the match is marked
# preview has Add to finding, Open viewer, Copy menu (hash, artifact ID, path), Delete, SHA-256,
#   evidence, path, size, index status
# "Also here" chips list the file's identifiers; clicking one applies the identifier filter
# removing the identifier chip restores the full list
# preview shows the file content; the viewer keeps maximise and previous/next match
# still reachable: index, rebuild index, Show all, regex limit notice, hybrid fallback warning,
#   "search not audited" warning
# below 1100 px the preview moves below the results; no horizontal scrollbar on the page
# a file named "<img src=x>" and a 300-character path are shown literally and elided
# run_query("a.b@c.com"), run_query("C:\\x\\y") and run_query('"unclosed') raise nothing and show
#   results or a plain message
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Rearrange the existing widgets; keep `SearchWorker`, `IndexWorker`, `ArtifactDocumentDialog` and auditing as they are (add `identifier` to the audited search details). Draw rows with a delegate over `ArtifactTableModel`.
- [ ] **Step 4:** Run both files plus `tests/test_artifacts_content_filter.py`, `tests/test_artifact_open.py`, `tests/test_artifact_hash_inspector_isolated.py`, `tests/test_search_background_isolated.py`. Expected: PASS.
- [ ] **Step 5:** Screenshot, compare with `v3-2-files.png`. Commit `feat: Files page in the new layout`.

### Task 7: Add to finding

**Files:**
- Create: `app/ui/add_to_finding.py`, `tests/test_add_to_finding.py`
- Modify: `app/findings/service.py`, `app/ui/pages/findings_page.py` (`_on_link_artifact` uses the service method), `app/ui/main_window.py` (open the dialog from the Files signal)

**Interfaces:**
- Produces:
  - `FindingService.add_sources(finding_id: int, artifact_ids: list[int], relevance: str, actor: User) -> int` (number added; does not commit)
  - `FindingService.draft_targets(case_id: int) -> list[Finding]` (drafts that are not identity hypotheses)
  - `class AddToFindingDialog(QDialog)(service, case_id, artifacts: list[Artifact], user, parent=None)`; `exec()` accepted means committed; `added: int`

- [ ] **Step 1: Write the failing tests**

```python
# adds 2 links with relevance "contradicts" and one "link_artifact" audit event per link
# an already linked file is skipped and not counted
# identity hypothesis -> ValueError, nothing written
# one artifact from another case or removed evidence in the list -> ValueError, nothing written
# read-only user -> PermissionError, nothing written; the dialog shows a plain message
# dialog offers drafts only plus "New finding" (requires a title); relevance choices are
#   supports, contradicts, contextual; with several files it lists them before confirming
# findings page "Link file" with a typed artifact ID behaves as before
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Validate every artifact before linking any. Move the audit call and review invalidation used by `_on_link_artifact` into the service (reuse `invalidate_reviewed_sources` in `app/findings/identity.py` if it already covers it).
- [ ] **Step 4:** Run this file, `tests/test_findings_page.py`, `tests/test_finding_write_authorization_isolated.py`. Expected: PASS.
- [ ] **Step 5:** Commit `feat: add files to a finding from Files`.

---

# Stage 3: Ask AI

### Task 8: Fit the AI context instead of refusing

**Files:**
- Modify: `worker/main.py` (`generate`), `app/ui/pages/ai_analysis_page.py` (`AskWorker.run`, grounding guidance in `_generate`)
- Test: `tests/test_ai_latency_limits_isolated.py` (replace `test_oversized_evidence_is_rejected_before_model_call`)

**Interfaces:**
- Produces: `AskWorker` result gains `sources_retrieved: int` (passages sent to the worker); `citations` lists only those the worker used.

- [ ] **Step 1: Write the failing tests** (2048 context, 512 max tokens, model call stubbed)

```python
# one 10000-char passage: success, one citation, passage_end - passage_start == the budget,
#   and the prompt holds no more evidence text than the budget
# passages of 1000, 1000, 100000 chars: citations are sources 1 and 2, the third is left out whole
# passages of 100000 then 1000 chars: only source 1, shortened
# conversation and raw modes unchanged
# the guidance sent by the app no longer mentions artifact ID or character offsets
```

- [ ] **Step 2:** Run. Expected: FAIL ("context budget" error).
- [ ] **Step 3:** Delete the refusal. In the passage loop include whole passages in rank order; shorten only when no passage has been included yet; stop at the first that does not fit. Remove the artifact-ID/offset sentence from the app's guidance.
- [ ] **Step 4:** Run this file and `tests/test_ai_citation_offsets_isolated.py`. Expected: PASS.
- [ ] **Step 5:** Commit `fix: fit retrieved passages to the model context`.

### Task 9: Claim splitting and "Ask next"

**Files:**
- Create: `app/ai/claims.py`, `tests/test_claims.py`
- Modify: `app/analysis/service.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Segment: text: str; kind: Literal["claim", "unsourced", "other"]; sources: tuple[int, ...]`
  - `split_claims(answer: str, source_numbers: set[int]) -> list[Segment]` (empty list means "show the whole answer")
  - `ask_next(identifiers: list[str]) -> list[str]`
  - `AnalysisService.top_identifiers(case_id: int, artifact_ids: list[int], limit: int = 3) -> list[str]` (most files among those given, then value; no paths or timestamps)

- [ ] **Step 1: Write the failing tests**

```python
def test_nothing_lost():
    for reply in CORPUS:  # sentences, bullets, numbered list, table, fenced code, "Warning:" tail, CRLF, unicode
        parts = split_claims(reply, {1, 2, 3})
        assert not parts or "".join(p.text for p in parts) == reply

# "A was sent [Source 2]." -> claim, (2,)
# "Both agree [Source 1, 3]." -> (1, 3)
# "A was sent. [Source 1] B followed." -> the label belongs to the first sentence
# "e.g. file v1.2.txt was opened [Source 1]." stays one sentence; "10.0.0.1" is not split
# label 7 with sources {1, 2} -> unsourced
# table rows, fenced code and "Warning: ..." are "other" even with labels
# no usable label anywhere, or source_numbers empty -> []
# ask_next([]) == []
# ask_next(["x", "y", "z", "w"]) == [
#     "Which files mention x, and what do they say about it?",
#     "What happened around y, in time order?",
#     "What else is connected to z?"]
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Cut the reply into blocks (fence, table, warning, list item, paragraph) and sentences inside paragraphs, keeping each piece's trailing whitespace so joining restores the reply. Label pattern: `\[Source\s+\d+(?:\s*,\s*\d+)*\]`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat: split AI answers into checkable claims`.

### Task 10: Ask AI page

**Files:**
- Create: `app/ui/claim_view.py`, `tests/test_claim_view.py`
- Modify: `app/ui/pages/ai_analysis_page.py` (`ChatMessageWidget`, `AIAnalysisPage` layout, `_on_answer`, `_on_save_finding`, `_load_saved_conversation`; replace `CitationPanel` contents with source cards)

**Interfaces:**
- Consumes: Task 9, Task 8 (`sources_retrieved`), `show_artifact` (Task 6).
- Produces:
  - `class ClaimAnswerView(QWidget)(answer: str, citations: list[dict], parent=None)`: signal `ticks_changed()`, `ticked() -> list[Segment]`
  - `class SourceCard(QFrame)` with signal `opened(int)` (artifact db id)
  - `AIAnalysisPage._save_checked_claims()`

- [ ] **Step 1: Write the failing tests**

```python
# claim rows have tick boxes with accessible names; unsourced rows show "no source" and no box
# counter reads "1 of 3 checked"; the banner reads "AI wrote this. Check each claim."
# a note says ticks last only for this session; a reloaded conversation starts unticked
# no claims -> the whole answer renders as today (markdown or plain)
# general chat: no tick boxes, says it did not use case files
# "Used 2 of 4 sources" when fewer were sent than retrieved; source cards list only the used ones
# each source card shows number, file, snippet and time, and opens the file
# save button disabled until a tick, disabled again after saving until ticks change
# saving ticked claims: title == question, description == ticked texts, conclusion == today's AI draft
#   text, ai_answer == full reply, ai_citations and file links == only the ticked claims' sources
# "Save whole answer as draft finding" is in the menu and behaves as today
# read-only user: refused with a plain message, nothing written
# an answer containing "<img src=x>" shows it literally in a claim row
# "Ask next" fills the composer and does not send
# earlier exchanges stay above, scrollable; below 1100 px sources move below
# still reachable: model, mode, follow linked entities, cloud switch and warning, Stop, up/down recall,
#   clear context, refresh, pull embedding model, status strip
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Each answer widget builds from the stored reply plus citations, so the stored text never changes. Source numbers come from each citation's `source_number`.
- [ ] **Step 4:** Run this file and `tests/test_ai_markdown_render.py`, `tests/test_ai_responsive_layout.py`, `tests/test_ai_findings_source_display_isolated.py`, `tests/test_ai_provenance_selected_model_isolated.py`. Expected: PASS.
- [ ] **Step 5:** Screenshot, compare with `v3-3-ask-ai.png`. Commit `feat: Ask AI with checkable claims`.

---

# Stage 4: time spine

### Task 11: Time-of-day and undated filtering

**Files:**
- Modify: `app/artifacts/filters.py`, `app/artifacts/service.py` (all five result paths), `app/ui/pages/artifacts_search_page.py` (`_date_range`, remove `_filter_results_by_date`, `SearchWorker`)
- Test: `tests/test_time_filter.py`, update `tests/test_search_end_date_boundary_isolated.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class TimeFilter: field: Literal["created", "modified"] = "created"; start: datetime | None = None; end: datetime | None = None; undated: bool = False` (aware datetimes; `undated=True` ignores bounds and selects rows without that field)
  - `TimeFilter.sql_bounds() -> tuple[str | None, str | None]`
  - `SearchService` methods take `time_filter: TimeFilter | None` in place of `date_from`, `date_to`
  - `ArtifactsSearchPage.set_time_filter(TimeFilter | None)` and signal `time_filter_changed(object)`

- [ ] **Step 1: Write the failing tests**

```python
# for list, keyword, regex, semantic (Qdrant stubbed) and hybrid:
#   files at 09:59:59, 10:00:00, 11:00:00, 11:00:01 local; filter 10:00-11:00 returns the middle two
#   field="modified" uses modified_time
#   undated=True returns only files lacking the field
# a row stored without a fraction ("2026-01-01 10:00:00") on the start bound is included
# local-to-UTC: with a fixed +05:30 zone, 00:30 local on the 2nd matches a file stored 19:00 UTC on the 1st
# Files date chip presets and custom dates produce local-day bounds; it offers Created or Modified
# a "no date" chip applies undated=True and the headline matches the rows
# audit details of a search record field, start, end
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Compare in SQLite's stored text form (naive UTC): start as `%Y-%m-%d %H:%M:%S`, end as `%Y-%m-%d %H:%M:%S.999999`; in ORM queries `type_coerce` the column to `String`. Semantic results are filtered after the limit and `last_capped` is set so the headline says "N results shown".
- [ ] **Step 4:** Run both files, `tests/test_search.py`, `tests/test_trust_search.py`. Expected: PASS.
- [ ] **Step 5:** Commit `feat: filter by time of day on created or modified`.

### Task 12: Spine widget and wiring

**Files:**
- Create: `app/artifacts/timeline_bins.py`, `app/ui/case_loader.py`, `app/ui/time_spine.py`, `tests/test_time_spine.py`
- Modify: `app/artifacts/service.py`, `app/findings/service.py`, `app/ui/main_window.py`, `app/ui/pages/ai_analysis_page.py` (range note), `app/ui/pages/artifacts_search_page.py` (`_load_case_artifacts` off thread)

**Interfaces:**
- Consumes: `TimeFilter`, `set_time_filter` (Task 11).
- Produces:
  - `SearchService.case_times(case_id: int) -> list[tuple[int, datetime | None, datetime | None]]` (db id, created, modified)
  - `FindingService.source_artifact_ids(case_id: int) -> set[int]`
  - `build_bins(times: list[datetime], max_bins: int) -> list[tuple[datetime, datetime, int]]` (local start, end, count)
  - `class CaseLoader(QObject)`: `load(key: str, fn: Callable[[Session], T], done: Callable[[T], None], failed: Callable[[str], None])`, `reset()`, `shutdown()`
  - `class TimeSpine(QWidget)`: signals `range_changed(object)`, `undated_requested()`, `show_files_requested()`; methods `set_rows(rows)`, `set_marks(db_ids: set[int])`, `set_filter(TimeFilter | None)`, `set_filtering(bool)`, `set_loading()`, `set_error(message: str, retry: Callable)`
  - `CaseShell.time_filter: TimeFilter | None`

- [ ] **Step 1: Write the failing tests**

```python
# build_bins: len <= max_bins for spans of 10 minutes, 3 days, 4 years; counts sum to len(times)
# build_bins with 1601, 1970, 2099 and 100 recent times: no error, len <= max_bins
# default field "created" if any row has it, else "modified"; readout names the field
# the spine's Created/Modified control switches bars, readout and the shared range
# chip "2 files have no date"; with a range active it says they are hidden; selecting it emits undated_requested
# "All 10 files" and Esc clear; Right moves the cursor, Shift+Right extends and emits range_changed
# no dated files: one line of text, no bars
# one range per case: set on the spine -> Files date chip shows it, and the reverse; cleared on case switch
# Files filters; Board receives it; AI and Findings pages show marks only and offer "Show these files",
#   which opens Files with the range
# Ask AI shows "The time range does not limit what Ask AI searches" while a range is set,
#   and AskWorker is given no time filter
# CaseLoader: a result from before reset() is never delivered; an exception calls failed(); retry reloads
# 10,000 rows: set_rows plus a repaint takes under 0.5 s
# 10,000 files: switching to Files returns in under 0.5 s (the listing loads through CaseLoader
#   and shows "Loading"; a failure shows retry)
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Bin widths come from a ladder (1 min, 5 min, 15 min, 1 h, 6 h, 1 day, 7 days, 30 days, 91 days, 1 year, 10 years), the smallest giving at most `max_bins`. `CaseLoader` runs `fn` on a tracked `QThread` with its own session from `get_session_factory()()` and drops results whose generation is old; `CaseShell.set_case_context` calls `reset()`, and `NavigationController.shutdown` calls `shutdown()`. Bins are computed on resize and data change, not in `paintEvent`.
- [ ] **Step 4:** Run this file and `tests/test_case_grouped_navigation.py`. Expected: PASS.
- [ ] **Step 5:** Screenshot dated, undated and empty cases. Commit `feat: time spine shared by case pages`.

---

# Stage 5: Board

### Task 13: Next-step corrections

**Files:**
- Modify: `app/cases/service.py` (`get_case_overview`)
- Create: `tests/test_next_step.py`

**Interfaces:**
- Produces: `next_action` gains `part: Literal["evidence", "examine", "index", "findings", "report", "done"]`.

- [ ] **Step 1: Write the failing tests**

```python
# each existing action carries its part: register/integrity/verify=evidence, failed/remaining/empty=examine,
#   indexing/entity analysis=index, review findings=findings, generate report=report
# archived evidence is not counted as awaiting examination
# a file whose text is only spaces and newlines does not ask for indexing
# no verified finding -> title "Record findings", key "findings", part "findings"
# completed report newer than the latest "finding" audit event -> title "Case is up to date", part "done"
# a finding event after that report -> "Generate a case report"
# an integrity failure beats every later action
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the three corrections and `part`.
- [ ] **Step 4:** Run this file and `tests/test_overview_page.py`. Expected: PASS.
- [ ] **Step 5:** Commit `fix: next step counts only work that can be done`.

### Task 14: Link map query

**Files:**
- Modify: `app/analysis/relationships.py` (extract `hub_limit`), `app/analysis/service.py`
- Create: `tests/test_link_map_query.py`

**Interfaces:**
- Consumes: `TimeFilter`, `IdentifierFilter`.
- Produces:
  - `hub_limit(artifact_total: int, settings: RelationshipSettings) -> int`
  - Frozen dataclasses in `app/analysis/service.py`: `MapIdentifier(identifier: IdentifierFilter, file_count: int, first_seen: datetime | None, last_seen: datetime | None)`; `MapFile(db_id: int, artifact_id: str, name: str, time: datetime | None, mention_line: int | None, sha256: str | None)`; `MapLink(node: MapIdentifier, status: str, score: float)`; `LinkMap(centre: MapIdentifier, files: list[MapFile], more_files: int, linked: list[MapLink], more_linked: int)`
  - `AnalysisService.link_map(case_id: int, field: str = "created", time_filter: TimeFilter | None = None) -> LinkMap | None`

- [ ] **Step 1: Write the failing tests**

```python
# centre is the identifier in most files; ties break by value; same result twice
# FILE_PATH and TIMESTAMP are never the centre; a value in more than max(8, int(total*0.5)) files is skipped
#   (total = files with entities, over the whole case even when a range is set)
# at most 8 files, earliest first, undated last, then name; more_files counts the rest
# at most 4 linked identifiers by score then value; rejected excluded; status "pending"/"confirmed" kept
# mention_line == 3 when the stored offsets match the text; None when offsets are absent or do not match
# removed evidence excluded; a time filter limits files and counts; no entities -> None
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement with one entity query per step (no per-file queries); `build_relationships` uses the extracted `hub_limit`.
- [ ] **Step 4:** Run this file `tests/test_crypto_relationship_rebuild_isolated.py`, `tests/test_relationship_sample_provenance.py`, `tests/test_ambiguous_relationship_ui.py`. Expected: PASS.
- [ ] **Step 5:** Commit `feat: link map query`.

### Task 15: Board page and painted map

**Files:**
- Create: `app/ui/link_map.py`, `app/ui/pages/board_page.py`, `tests/test_board_page.py`
- Modify: `app/ui/main_window.py` (`overview` uses `BoardPage`), `app/ui/pages/__init__.py`, `app/ui/time_spine.py` (identifier pin), `tests/test_gui_polish.py` and `tests/test_ui_first_fixes.py` (both use the old overview page)
- Delete: `app/ui/pages/overview_page.py` and `tests/test_overview_page.py`, `tests/test_overview_responsive_layout.py` after their assertions that still apply are in `tests/test_board_page.py`

**Interfaces:**
- Consumes: Tasks 12, 13, 14, `add_to_finding` (Task 7), `show_identifier`, `show_artifact`.
- Produces:
  - `class LinkMapWidget(QWidget)`: `set_map(LinkMap | None, empty_message: str)`, signal `selected(object)` (`MapIdentifier` or `MapFile`), signal `more_requested(object)`
  - `class BoardPage(QWidget)`: `next_action_requested(str)`, `show_identifier_requested(object)`, `show_file_requested(int)`, `ask_requested(str)`, `add_to_finding_requested(object)`, `open_full_map_requested()`, `history_requested()`; `set_case_context(context)`, `set_time_filter(TimeFilter | None)`, `on_page_shown()`, `shutdown()`
  - `TimeSpine.set_pin(when: datetime | None, label: str)`

- [ ] **Step 1: Write the failing tests**

```python
# next-step card shows title, detail and a button to next_action["key"]
# five-part bar: current part brass, earlier green, later grey, all green for "done"; each part has a text state
# stage warnings and running/failed states are listed under the card
# card never says a report contains only verified findings
# map points are reachable by Tab, positions are the same on two paints, selecting fills the inspector
#   and does not recentre; pending links dashed, confirmed solid
# "first mention, line N" appears only with a mention_line
# identifier inspector: type, value, file count, first and last seen, "Show the N files",
#   "Ask AI about it" (fills, does not send), "Add to finding" (lists files first)
# file inspector: name, time, SHA-256, "Open in Files"
# "+N more" opens Files with the identifier; "Open full map" opens entities with Board highlighted
# case record lists latest audit and custody entries and the removed-artifact/report history note
# empty states: no evidence -> add evidence; no examination -> run one; no analysis -> wait or start it
# a time range changes map and inspector only
# loading shows in place; a failed map query shows retry and leaves the card and record visible
# a 300-character value and "<b>x</b>" are elided and literal
# below 1100 px the right column moves below the map
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Centre plus ring positions, no animation. Load `link_map` through `CaseLoader`; reuse `StateStackedWidget`. Pin the selected identifier's `first_seen`.
- [ ] **Step 4:** Run this file and `tests/test_case_grouped_navigation.py`, `tests/test_demo_offscreen_rehearsal.py`, `tests/test_gui_polish.py`, `tests/test_ui_first_fixes.py`. Expected: PASS.
- [ ] **Step 5:** Screenshot full and empty cases, both themes; compare with `v3-1-board.png`. Commit `feat: Board with link map and next step`.

---

# Stage 6: Findings

### Task 16: Chain of proof

**Files:**
- Create: `app/ui/proof_chain.py`, `tests/test_proof_chain.py`
- Modify: `app/findings/service.py`, `app/ui/pages/findings_page.py` (`FindingDetailPane`, `FindingsPage` layout)

**Interfaces:**
- Consumes: `EvidenceService.hash_state` (Task 2), `make_snippet` (`app/artifacts/service.py`), `_source_label`.
- Produces:
  - Frozen dataclasses: `ProofFile(db_id: int, artifact_id: str, label: str, snippet: str, sha256: str | None, time: datetime | None, relevance: str)`; `ProofGroup(examination: str | None, evidence: str | None, hash_state: HashState | None, files: list[ProofFile])`
  - `FindingService.proof_chain(finding_id: int) -> list[ProofGroup]`
  - `class ProofChain(QWidget)`: `set_groups(groups)`, signals `unlink_requested(int)`, `open_requested(int)`

- [ ] **Step 1: Write the failing tests**

```python
# files group by (examination job, evidence); two examinations give two groups
# a file with no examination job shows "Examination record missing"; unavailable evidence says so
# each file shows artifact ID, snippet, SHA-256 ("not recorded" if none), time, relevance, unlink
# each group shows the evidence hash state with the same words as the seal; removed evidence is marked
# a finding with no files says to link one
# list has both filters; status words: draft, under review, verified, rejected
# buttons: Mark under review, Mark verified (today's rules), Reject, Edit; More menu: link file,
#   new identity hypothesis, add source, remove source, AI suggestions; New finding above the list
# a file named "<img src=x>" is shown literally
# below 1100 px the chain moves below the detail
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Hash state is computed once per evidence item per load. Spine marks show the chain's file times.
- [ ] **Step 4:** Run this file, `tests/test_findings_page.py`, `tests/test_finding_empty_badges_isolated.py`, `tests/test_ai_findings_source_display_isolated.py`. Expected: PASS.
- [ ] **Step 5:** Screenshot, compare with `v3-4-findings.png`. Commit `feat: findings chain of proof`.

---

# Stage 7: remaining pages

### Task 17: Restyle the other pages and check the whole app

**Files:**
- Modify: `app/ui/pages/` evidence, examination, reports, audit, entities, sign-in and global pages; `app/ui/theme/professional.qss`
- Test: the `*_responsive_layout.py` files, `tests/test_evidence_page.py`, `tests/test_report_sections_wrapping_isolated.py`, `tests/test_evidence_dialog_long_paths_isolated.py`

- [ ] **Step 1: Write the failing test** in `tests/test_theme.py`: no `#rrggbb` literal appears in `app/ui/**/*.py` outside `theme/palettes.py`.
- [ ] **Step 2:** Run. Expected: FAIL, listing the files to change.
- [ ] **Step 3:** Replace literals with palette tokens; apply `Panel`, `Headline`, `Mono`; replace any page header that repeats the top bar with a title row. No layout or behaviour changes.
- [ ] **Step 4:** Run every test file named in this plan, one per process. Expected: PASS apart from the known failing files.
- [ ] **Step 5:** Screenshot every screen in both themes at 1366x728 and 1000x700, plus an empty case. Walk the spec's anti-goals one by one and write down what was checked. Update the page names in `AGENTS.md` ("Case-Scoped Navigation").
- [ ] **Step 6:** Commit `style: remaining screens in ink and brass`.
