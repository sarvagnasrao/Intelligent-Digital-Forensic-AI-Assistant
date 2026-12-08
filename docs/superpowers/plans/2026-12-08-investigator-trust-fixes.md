# Investigator Trust Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix ten defects that lose evidence, hide failures, crash the app or let evidence run.

**Architecture:** Small, local changes inside existing services, pages and the worker. No new modules.

**Tech Stack:** Python 3.12, PySide6, SQLAlchemy/SQLite FTS5, FastAPI worker, pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-investigator-trust-fixes-design.md`

## Global Constraints
- No new dependencies, no database migration, local commits only, nothing pushed.
- Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Tests run per file (`python -m pytest -q <file>`); the full run hangs.
- Each fix: write the test, watch it fail, change the code, watch it pass, commit.

## Review Focus
- Evidence named `report.pdf.exe` or `NOTES.TXT`: the first opens its folder, the second opens (task 7).
- A second user signing in without restarting: the report carries their name (task 1).
- Re-running a scan on rows stored without a partition offset: update, no duplicates (task 3).
- A question made only of stop words ("who was it?"): no SQL error, no match-everything query (task 6).
- A worker that is truly stopped still shows "Not running" (task 2).

## Task 1: Report generation and search crash (fixes 8, 9)
**Files:** `app/ui/pages/reports_page.py`, `app/ui/pages/artifacts_search_page.py`, `app/ui/main_window.py`; test `tests/test_trust_reports_and_threads.py`
- [ ] Tests: `ReportWorker.run()` with a real investigator's id emits `finished`, not `error`; `_on_generate` uses `nav.get_current_user()` over the stored user; a real search thread calls `_on_search_finished` on the GUI thread.
- [ ] `ReportWorker.run` loads `session.get(User, generated_by_id)` and passes that user.
- [ ] Search: store `self._active_generation`; connect worker signals to bound page methods.
- Evidence deletion callbacks: a test showed they already run on the GUI thread; unchanged.
- [ ] Commit.

## Task 2: Case creation and service status (fixes 6, 10)
**Files:** `app/ui/pages/case_management_page.py`, `app/util/procs.py`, `app/util/services.py`; test `tests/test_trust_cases_and_status.py`
- [ ] Tests: `_on_new_case` as INVESTIGATOR creates a case; `statuses()` against a health server answering after 2 s reports the worker running; against a closed port reports not running.
- [ ] Move the `session_scope` import above `if is_admin:`.
- [ ] `services.health_timeout(key) -> float`: 8.0 for the worker, 1.0 otherwise; pass it to every `http_ok`/`wait_http` call for that key (`wait_http` gains `timeout`).
- [ ] Commit.

## Task 3: Same path no longer overwrites (fix 2)
**Files:** `app/examination/service.py` (`_create_artifact_records`); test `tests/test_trust_artifact_identity.py`
- [ ] Tests: same path in two partitions gives two rows; live and deleted entry at one path give two rows; two deleted inodes at one path give two rows; re-run keeps the count; a legacy row without partition is updated.
- [ ] Key rows by (partition offset, path, deleted, inode if deleted) read from `metadata_json`; legacy fallback by path only when it is the sole candidate.
- [ ] Commit.

## Task 4: Deleted File Recovery (fix 1, after task 3)
**Files:** `worker/main.py` (`deleted_recovery`), `app/examination/service.py`; test `tests/test_trust_deleted_recovery.py`
- [ ] Tests: the operation scans every selected partition; the service stores `deleted_files` results as deleted artifacts.
- [ ] Loop partitions as `file_extraction` does; import the `deleted_files` result type.
- [ ] Commit.

## Task 5: One bad file (fix 3)
**Files:** `worker/main.py` (`walk_and_extract_artifacts`); test `tests/test_trust_bad_file.py`
- [ ] Tests: `extract_text_content` raising `ValueError` for one file keeps both files, with `read_error` and the hash; `ScanCancelled` still propagates.
- [ ] Add `except Exception` after the existing handlers.
- [ ] Commit.

## Task 6: Search errors, filters, AI questions (fixes 4, 5)
**Files:** `app/artifacts/service.py`, `app/ui/pages/artifacts_search_page.py`, `app/ui/pages/ai_analysis_page.py`; test `tests/test_trust_search.py`
**Produces:** `semantic_search` raises `SearchError`; `SearchService.last_warning: str | None`; `question_keyword_query(question: str) -> str`; `hybrid_search(..., keyword_query: str | None = None)`.
- [ ] Tests: no embedding / HTTP error / exception raise `SearchError`; empty success returns `[]`; hybrid keeps keyword hits and sets the warning; type filter finds a document; lowercase "and" is a word; the question query ORs meaningful words and is empty for stop words only.
- [ ] Implement; show the warning on the search page and AI Analysis.
- [ ] Commit.

## Task 7: Evidence cannot execute (fix 7)
**Files:** `app/ui/pages/evidence_page.py`, `app/ui/pages/artifacts_search_page.py`; test `tests/test_trust_open_file.py`
- [ ] Tests: `.bat`, `.ps1`, `.html`, `report.pdf.exe` open the folder from both actions; `.TXT`, `.png`, `.pdf` open; the Word script sets `AutomationSecurity = 3` before `Documents.Open`.
- [ ] One method `_open_evidence_file(path)` with the extension allow-list; both actions call it.
- [ ] Commit.

## Task 8: Verify
- [ ] Per-file run, compared with the baseline taken on `9ff5fb9`.
- [ ] On-screen check with the isolated test data.
