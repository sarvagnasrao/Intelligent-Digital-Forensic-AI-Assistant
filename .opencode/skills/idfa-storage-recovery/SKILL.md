---
name: IDFA storage and recovery
description: Use for SQLite, SQLAlchemy, Alembic, persistence, backup, restore or restart/reopen problems in IDFA. Identifies transaction ownership and open sessions before changing schema or data.
---

## Procedure
1. Find who owns the transaction/session for the operation; check for a second open session or a long-lived Qt reader.
2. Reproduce on a disposable database copy; never on a live case database.
3. Test three states: existing data preserved, fresh database created, interruption/reopen (migration or backup restore) consistent.
4. Add only additive, safe migrations; verify chain-of-custody and audit rows survive the restore.
5. Confirm a normal application restart sees the same case state.

## Entry points
`app/db/`, Alembic migration versions, `app/cases/service.py`, `app/audit/service.py`, `app/evidence/service.py`, `scripts/start_idfa.ps1`, `tests/test_db_schema.py`, `tests/test_case_archive_service.py`.

## Cheapest verification
```powershell
$env:QT_QPA_PLATFORM='offscreen'
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m pytest -p no:cacheprovider -q tests/test_db_schema.py tests/test_case_archive_service.py
```

## Stay unloaded when
The question is why a search returns the wrong document — use `idfa-search-grounding`.
