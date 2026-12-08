# Investigator trust fixes (batch 1)

**Date:** 2026-12-08 · **Base:** `improvement/gui-polish` (`9ff5fb9`) · **Branch:** `fix/investigator-trust`

## Why
IDFA should help an investigator as much as possible. New features are only useful
if the results underneath can be trusted, so these come first.

## Goals
No silently lost evidence, no failure that looks like "nothing found", and no way
for evidence to run on the examiner's machine.

**Not goals:** new features, UI redesign, schema changes, anything on
`release/idfa-desktop`.

## Approaches
- **A. Fix first, then add features (chosen).** Features come later but rest on correct data.
- **B. Features first.** Something new sooner, built on lost and overwritten results.

## The fixes

**1. Deleted File Recovery saves its results.**
`app/examination/service.py` imports only `artifacts` and `file_list`; the worker
sends `deleted_files`. Import that type too. The worker operation
(`worker/main.py`) also scans one offset only: loop over the selected partitions as
File Extraction does. Entries stay metadata-only; file content is not recovered.
(Full Examination already records deleted entries.)

**2. Same path no longer overwrites.**
Match an existing row on partition offset + path + deleted state, plus inode for
deleted entries, using values already in `metadata_json`. A legacy row with no
partition recorded matches by path only when it is the sole candidate. Re-running
the same scan must still update rows rather than duplicate them.

**3. One bad file no longer aborts the scan.**
In `walk_and_extract_artifacts`, catch any extraction error for that file, record
it in `read_error`, keep its hash and carry on. Cancellation and batch-delivery
failures still stop the scan.

**4. A failed semantic search says so.**
`semantic_search` currently returns `[]` on any error. Raise `SearchError` with a
plain reason. Hybrid search keeps the keyword results and shows a warning that
semantic search did not run, on both the search page and AI Analysis. A search
that runs and finds nothing still returns an empty list.

**5. Search filter and plain-English questions.**
- Type filter: bind the enum name (`DOCUMENT`), which is what the column stores.
- Search box: treat `AND`/`OR`/`NOT`/`NEAR` as operators only in capitals.
- AI Analysis: build the keyword query from the question's meaningful words,
  punctuation removed, joined with `OR`, ranked by relevance.

**6. Investigators can create cases.**
Move the `session_scope` import in `case_management_page.py` out of the
admin-only branch.

**7. Evidence cannot execute from "Open file".**
Send both "Open file" actions through one check. Launch only an allow-list of
extensions (images, `.txt`, `.log`, `.pdf`); everything else opens the containing
folder. The current MIME check is not enough, because `text/` includes scripts.

**8. Reports can be generated.**
The report worker passes a stand-in user object, so the permission check always
fails. Load the real account inside the worker. Take the generating user from the
current sign-in, because the page otherwise keeps the first user after a logout.

**9. Searching cannot crash the application.**
Search results reach the page through a plain `lambda`, so the table is updated
from the worker thread. Deliver them to page methods on the GUI thread. (The
evidence-deletion callbacks look similar but were tested and are safe.)

**10. Service status is not falsely "Not running".**
The worker's health check takes longer than the one-second timeout when Ollama or
Qdrant is off. Give the worker check a longer timeout.

**Also under fix 7:** opening an evidence `.doc`/`.rtf` through Word automation
runs with macros enabled. Force macros off before the document is opened.

**Order:** do fix 2 before fix 1, so imported deleted entries cannot overwrite live files.

## How we know it works
Each fix gets a test that fails before the change and passes after. The existing
tests are run per file before and after, and any new failure is investigated.
Live Ollama, Qdrant and E01 behaviour is not covered by these tests.

## Constraints
No new dependencies, no database migration, local commits only, nothing pushed.

## Left for later
Unaudited logins/searches/AI queries, tamper-evident audit log, unsandboxed
report templates, database restore open to read-only users, cloud query embedding
without consent, worker authentication, and the other reported defects.
