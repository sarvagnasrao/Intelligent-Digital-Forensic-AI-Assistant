# IDFA interface redesign: "ink and brass"

Date: 2026-12-08. Status: awaiting approval.
Reference mockup: `docs/design/gui-v3.html` (screens `#home`, `#files`, `#ask`, `#proof`), rendered as `docs/design/v3-*.png`.

## Intent

IDFA is a final-year project. The owner does not like the current interface and asked for one that is modern, professional, distinctive and premium, and approved the v3 mockup ("this looks gooddd!!!").

The interface should help an investigator follow a case: see what connects, narrow it by time, read the file, check what the AI claims, and trace a finding back to hashed evidence.

## Goals

1. The app looks and is laid out like the approved mockup.
2. Every action available today still has a reachable home.
3. Nothing on screen claims more than the records support.
4. Each build stage leaves a working app that could be demonstrated.

## Non-goals

- New forensic, search or AI capability, other than the small items listed under "Behaviour that is new".
- Fixing the ingestion weaknesses discussed earlier.
- Redrawing the global screens (case list, users, audit, tools, settings). The new rail and top bar are for the case shell only; global screens keep their layout and take the new colours and type.

## Anti-goals

The redesign has failed, even if it matches the pictures, if any of these happen:

- A green hash seal appears for evidence that has not been verified.
- AI text looks like established fact.
- A time filter silently hides undated files.
- An existing action can no longer be found.
- The window freezes while the map or time spine loads on a large case.

## Constraints

- No new dependencies. No database migration. Local commits only, nothing pushed.
- PySide6 on Windows 10. Fonts: Bahnschrift, Segoe UI, Consolas.
- The GUI reaches data only through the service classes.
- Case page keys (`overview`, `evidence`, `examination`, `artifacts`, `ai`, `entities`, `findings`, `reports`, `audit`) do not change.
- Threads follow `app/ui/qt_threads.py` (`track()` and `shutdown()`).
- Times are shown in local time using `app/util/time.py`.

## Approaches

| | What it is | Trade-off |
|---|---|---|
| A. Restyle | New colours and spacing on today's layout | Cheapest and lowest risk, but the structure the owner dislikes stays |
| B. Guided case flow | Pages arranged as numbered case stages (drawn as v1) | Easy for first-time users, but rejected as not distinctive |
| C. Investigation workbench | Link map, time spine, claim checking, chain of proof (drawn as v2, refined as v3) | Distinctive and built around investigating; needs custom-painted widgets |

Chosen: **C, the v3 version.** It reuses today's services and pages. The new work is two painted widgets (time spine, link map) and rearranged page layouts.

## Look

### Colours (dark)

| Role | Value |
|---|---|
| Window background | `#10141c` |
| Surface, raised surface | `#171d28`, `#1f2735` |
| Rail, time spine background | `#0b0f16`, `#0d1118` |
| Lines | `#2b3547` |
| Text, muted, faint | `#e9edf4`, `#8e9bb0`, `#5c687d` |
| Brass (actions, current selection) | `#e0ad5b`, tint `#2c2519` |
| File, entity | `#63c1bd`, `#a99bec` |
| Good, bad | `#7fca97`, `#ee7d72` |
| Hash seal border, fill | `#2f5741`, `#14261d` |

Colour never carries meaning alone: every status also has a word or icon. `faint` is for decoration and disabled items, not for text the user has to read.

These replace the `DARK` palette. The `dark`, `light` and `system` modes stay. For `LIGHT` (builder may tune for contrast; my call): background `#f4f6f9`, surface `#ffffff`, raised `#eaeef4`, line `#d3dae5`, text `#171d28`, muted `#556278`, brass `#8a5a12`.

### Type and shape

Bahnschrift for headings and large numbers, Segoe UI for body text, Consolas for hashes, identifiers and file content. Sentence case. Corner radius 8 px for controls, 12 px for panels. No drop shadows or gradients except where the mockup shows the next-step card.

## Frame

Designed at 1366x728.

```
+------+-----------------------------------------------------------+
|      | Case title, number   [Search or run a command]  seal  AI  |  52 px
| rail +-----------------------------------------------------------+
| 80px |                        page                               |
|      +-----------------------------------------------------------+
|      | time spine                                                |  104 px
+------+-----------------------------------------------------------+
```

Below about 1100 px wide, right-hand panels move below the main content or collapse behind a button. No horizontal scrolling of the whole window.

### Rail

| Rail item | Page key |
|---|---|
| Board | `overview` |
| Evidence | `evidence` |
| Examine | `examination` |
| Files | `artifacts` |
| Ask AI | `ai` |
| Findings | `findings` |
| Report | `reports` |
| History | `audit` |

- `entities` has no rail item. It opens from "Open full map" on the Board and from quick navigation, with Board highlighted and a "Back to board" button. All its tabs (relationships, entities, timeline, analysis queue) stay as they are. (My call.)
- The "ID" mark returns to all cases. (My call.)
- The foot of the rail holds what the global header offers today and a case still needs: signed-in user, sign out, Settings, About and notifications. Theme stays in Settings.
- A brass dot marks the rail item where the Board's next step is carried out.

### Top bar

- **Case title and number.** Selecting it shows status, priority, investigator and "Edit case".
- **Command box (Ctrl K).** Opens the existing quick switcher. The switcher only filters fixed routes today, so it gains one entry that carries the typed text and is never filtered out: "Search this case for ...", which opens Files with the query. Ctrl K is bound per shell: on global screens it keeps focusing the case search as now. Ctrl+Shift+P keeps working.
- **Evidence seal**, from the latest recorded verification of each evidence item not removed from the case. It never re-hashes on its own: it reports the last verification, not the current contents, and its tooltip says so. First matching rule wins:

  | State | Text |
  |---|---|
  | no evidence | "No evidence yet" (neutral) |
  | any stored copy, or any part of a segmented image, missing | "Evidence file missing" (bad) |
  | any latest verification or reference hash mismatched | "Hash mismatch" (bad) |
  | any item never verified | "N items not verified" (neutral) |
  | otherwise | "Evidence hash matches" (good), with the oldest verification time in the tooltip |

  Selecting it opens Evidence.
- **AI chip.** Describes the model selected in the Ask AI composer, which is what a question will actually use (on other pages, the same selection; before one exists, the configured default). A cloud model shows "Cloud AI on" in brass, because data leaves the machine. A local model shows "Local AI ready" only if Ollama and that model are available, otherwise "Local AI unavailable". "Checking" while unknown. Other service states (worker, vector store, embeddings) stay in the AI page's status strip.

## Time spine

One hand-painted widget (`QPainter`), shared by all case pages.

- Bars count files by timestamp in local time. A small control chooses **Created** or **Modified**, and the readout names the choice. Default: Created if any file in the case has it, otherwise Modified. Ordinary-file examinations record no creation time, so a fixed Created default would show such a case as undated.
- Bin width follows the case's time span (minutes up to months), so there are never more bars than pixels.
- Files without the chosen timestamp are counted in a chip, "N files have no date". Selecting the chip lists them. While a time filter is active the chip says they are hidden.
- Pins mark finding sources and, once the Board exists, the selected identifier's first appearance.
- Drag selects a range; Esc or "All N files" clears it. Keyboard: arrows move, Shift+arrows extend.
- There is **one range per case**, held in memory. The Files date chip shows and edits that same range, including Created or Modified.
- On **Files** the range filters the results. On **Board** it filters the link map and the identifier inspector only; the next step card, seal and case record are never filtered.
- On **Ask AI** and **Findings** the spine marks the times of the sources shown; a drag offers "Show these files", which opens Files with the range. On other case pages it is display only with the same offer.
- The range never limits what Ask AI searches. Ask AI says so if a range is active. (My call.)
- A case with no dated files shows one line of text and no empty chart.

## Pages

### Board (`overview`)

```
+---------------------------------------+------------------------+
| What connects in this case            | Next step              |
|                                       +------------------------+
|        link map                       | Selected identifier    |
|                                       +------------------------+
|                         Open full map | Case record            |
+---------------------------------------+------------------------+
```

**Link map** (painted widget).

- Centre: the identifier found in the most files. File paths and timestamps are never chosen, nor are values over the hub limit the analysis already applies (`app/analysis/relationships.py`: `max(8, int(total * hub_fraction))`, counted over files that have entities). Reuse that rule. Ties break by value, so the map does not change between visits.
- Around it: up to 8 files containing it (earliest chosen timestamp first, undated last, then name) and up to 4 identifiers linked to it by a stored relationship (highest score first, then value). More are summarised as "+N more", which opens Files filtered to the identifier.
- A file line is labelled "first mention, line N" only when the entity has a stored offset that still matches the value in the stored text. Offsets cover the first occurrence only and are sometimes absent; then there is no label.
- Links between identifiers that nobody has reviewed are dashed; confirmed are solid; rejected are not drawn.
- Selecting a point fills the inspector and does not recentre the map. Points are reachable by Tab. Positions are computed (centre and ring), with no physics or animation.
- Empty states say what to do: add evidence, run an examination, or wait for or start analysis.

**Next step card.** The rules already exist: `get_case_overview().next_action` in `app/cases/service.py` covers registering, failed integrity, unverified evidence, failed and remaining examinations, empty extraction, indexing, entity analysis, review and reporting. The card shows that title and detail, with a button to its page. A hash problem therefore always comes first.

The five-part bar is read from the same result: the part containing the current action is brass, earlier parts green, later parts grey.

| Part | Contains these actions |
|---|---|
| Evidence | register, integrity failed, unverified |
| Examine | failed, remaining, empty extraction |
| Index | indexing, entity analysis |
| Findings | review findings |
| Report | generate report |

Three corrections to that service, with tests:

- Leave archived evidence out of the examination count, since it cannot be examined.
- Count only non-blank text as needing an index; whitespace-only files can never be indexed.
- Before "generate report": if there is no verified finding, the action is "Record findings". If a completed report is newer (`completed_at`) than the latest `finding` audit event, the card says the case is up to date and all parts are green.

Reports include findings of every status, so the card never implies a report contains only verified ones.

**Inspector.** For an identifier: type, value, number of files, and first and last seen (earliest and latest chosen timestamp among those files). Buttons: "Show the N files", "Ask AI about it" (fills the question, does not send), "Add to finding". For a file: name, time, SHA-256 and "Open in Files".

**Case record.** The latest audit and custody entries, and today's note about removed artifacts and report history. Selecting opens History.

**Today's overview content.** Its buttons are covered by the next step card, the rail and the case title menu. Its stage warnings and running or failed states appear as a short list under the next step card. The count cards are dropped; each page already shows its own counts. (My call.)

### Files (`artifacts`)

Headline, then search box with **Exact words / By meaning / Both** (today's keyword, semantic, hybrid), filter chips (type, evidence, content, regex, date range, identifier, no date), result rows (name, snippet with the match marked, time) and a preview pane.

The headline must be true:

- "N files mention X" only for an identifier filter, or an exact search whose results were not capped.
- Otherwise "N results for X"; for meaning search or a capped list, "N results shown". (Today keyword caps at 50, semantic at 20, regex scans 5000.)
- With no query: "N files in this case".

Preview pane: Add to finding, Open viewer, Copy menu (hash, artifact ID, path), Delete, content, SHA-256 and "Also here" identifier chips. It reuses today's viewer, so line numbers appear on plain text only and other files show today's extraction status wording.

Kept: evidence, path, size and index status in the preview; viewer maximise; previous and next match; index and rebuild index; regex limit notice; hybrid fallback and "search not audited" warnings; "Show all". Regex stays disabled for meaning-only search.

### Ask AI (`ai`)

```
| Question (headline)                         | Sources            |
| AI wrote this. Check each claim.   1 of 3   | [1] name, snippet  |
| [x] claim ... [1]                           | [2] name, snippet  |
| [ ] claim ... [2][3]                        |                    |
| Save checked claims | Copy answer           |                    |
| Ask next: ...                               |                    |
| composer: model, mode, Send                 |                    |
```

- A **claim** is a sentence or list item carrying a label that matches the `source_number` of a retrieved source (not its position in the list). Accept `[Source 2]` and `[Source 1, 3]`; a label after the full stop belongs to the sentence before it. It gets a tick box.
- Tables, code blocks and the worker's appended "Warning:" text are never claims.
- Text without a usable label stays in the answer, unticked and marked "no source". If no claim can be found, or sources carry no numbers, the whole answer is shown as today.
- Splitting must not lose or reorder any text of the reply. The stored reply is unchanged.
- Remove the app's extra guidance asking the model to cite artifact ID and character offsets; it conflicts with the worker's `[Source N]` instruction.
- Ticks are the investigator's reading aid and last only for the session. Reloaded answers start unticked. The screen says so.
- "Save checked claims as draft finding" is enabled once something is ticked. Title: the question. Description: the ticked text. Conclusion: as today's AI draft. Stored AI answer: the full reply. Citations and file links: only those of ticked claims. It disables again until the ticks change. "Save whole answer as draft finding" (today's action) stays in the menu.
- Earlier questions and answers remain above the current one, scrollable.
- Source cards show number, file, snippet and time; selecting opens the file.
- Kept: model choice, Auto / Search evidence / General chat, follow linked entities, cloud AI switch and its warning, Stop, up and down question recall, clear context, refresh, pull embedding model, status messages. General chat shows no claim ticks and says it did not use case files.

### Findings

Three columns: list with both filters above it and status words and colours (draft brass, under review violet, verified green, rejected red); detail with title, description, conclusion and actions; **chain of proof**: linked files grouped by examination and evidence item (several groups if needed). Each file shows artifact ID, short snippet, SHA-256, time and relevance (supports, contradicts, contextual), with unlink on the file. Each group ends in its examination and its evidence item with its hash state (same rules as the seal). A missing step is shown as missing, not left out. Reuse today's source label helper in `findings_page.py`.

Actions: Mark under review, Mark verified (today's rules), Reject and Edit are buttons; link file, new identity hypothesis, add and remove source and AI suggestions sit in a "More" menu; "New finding" stays above the list. Identity-hypothesis sources keep their existing picker. "Link file" keeps today's typed artifact ID.

### Evidence, Examine, Report, History, sign-in

Not drawn. They keep their current layout and behaviour and take the new colours, type, radii and button styles. A page title row replaces any header that repeats the top bar. Further layout changes would need their own mockup.

## Behaviour that is new

Everything else is rearrangement.

1. **Time-of-day filtering.** Today the service filters whole UTC days on `created_time`, and the Files page filters again by `.date()`. Replace both with one filter taking created or modified and datetime bounds: convert local bounds to UTC and compare in the same text form SQLite stores. Apply it to list, keyword, regex, semantic and hybrid results. Semantic results are filtered after the result limit, so the screen says "N results shown".
2. **Identifier and undated filters** for Files, used by "Show the N files", "+N more", "Also here" and the no-date chip. Membership comes from stored entities, not a text search, so counts agree with the map.
3. **Read-only queries** for bin counts, undated count, the map's centre and neighbours, and the seal state; the three next-step corrections above.
4. **Claim splitting and ticks.**
5. **Add to finding** from a file or identifier: pick a draft or create one, and choose relevance (it counts toward verification). Identity hypotheses are not offered, existing links are skipped, and for an identifier the file list is shown first. Linking and its audit entry move into one shared service method, since auditing lives in the findings page today.
6. **"Ask next"**: up to three fixed question templates filled with the top identifiers in the answer's sources, for example "Which files mention X, and what do they say about it?". No extra model call. (My call.)
7. **Fitting the AI context** (my call to include). Today the worker refuses a question when the retrieved passages exceed the model's context; on the owner's PC four full passages do that. Instead, include whole passages in rank order until the budget is full, shorten the first if it alone is too big, show "Used N of M sources", and list only the sources actually sent.

## Failure and large cases

- Map and spine data load off the UI thread and show "Loading" in place. A failed query shows what failed and a retry, and does not blank the rest of the page. Reuse `StateStackedWidget` in `app/ui/base.py`.
- Target: with 10,000 files, switching to Board or Files stays responsive and the spine paints from pre-computed counts, not from file rows.

## Build order

1. Palette, type and the frame (rail, top bar, seal, AI chip, rail dot from today's next action). All pages work inside it.
2. Files, with the identifier filter and Add to finding.
3. Fitting the AI context, then Ask AI.
4. Time spine, with the date filtering change, the no-date filter, and Ask AI's active-range note.
5. Board and link map, with the next-step corrections and the identifier pin on the spine.
6. Findings chain of proof.
7. Remaining pages restyled.

Until stage 4 the frame has no spine; until stage 5 the Board is today's overview in the new colours.

## Checking

Tests first for each stage, running only the affected test files. After each stage, screenshots of the real app are compared with the mockup, including an empty case and a light-theme pass. Tests that describe the old layout (grouped sidebar navigation in particular) are updated to the new one, not deleted without a replacement.

## Left to the builder

Widget and file structure, exact spacing, icons, animation (little or none), bin-width thresholds, and how the large page files are split while being reworked.
