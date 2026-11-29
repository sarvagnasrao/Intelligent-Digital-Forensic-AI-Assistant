---
name: IDFA debug and tests
description: Use for exceptions, tracebacks, hangs, flaky tests, or "tests pass but the feature is broken" in IDFA. Reproduce at the failing entry point, capture the first useful failure, fix the root cause, rerun the original reproduction, then widen coverage.
---

## Procedure
1. Reproduce through the real entry point (CLI command, Qt action, worker route) and capture the first useful failure with a bounded timeout.
2. Pick the smallest existing test that observes the defect; add one regression test only after the failure is understood.
3. Fix the root cause, not the assertion. Never remove tests or weaken expectations to get green.
4. Rerun the original reproduction first, then the targeted file, then the adjacent suite.
5. For hangs: name the specific test/operation; check Qt teardown, SQLite file locks and worker shutdown before retrying.

## Entry points
`tests/`, `app/analysis/runner.py`, `app/evidence/service.py`, `worker/main.py`, `scripts/verify_environment.py`.

## Cheapest verification
```powershell
$py="$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
$env:QT_QPA_PLATFORM='offscreen'
& $py -m pytest -p no:cacheprovider -q -x tests/<specific_file>.py
```

## Stay unloaded when
The work is a status question or a clean implementation with no failure — use `idfa-task-handoff`.
