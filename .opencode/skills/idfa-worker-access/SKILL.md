---
name: IDFA worker access
description: Use for desktop-to-worker calls, worker startup or authentication, registered-evidence access, case isolation and privacy in IDFA. Traces a real caller through the trusted service boundary and verifies both allowed and denied cases.
---

## Procedure
1. Trace one real caller (GUI or service) to the worker route; identify the token, DB path and trusted provider-config inputs.
2. Verify three cases with isolated data: no token denied, valid token allowed, unregistered/other-case evidence denied.
3. Confirm cloud keys and URLs are resolved worker-side and never appear in request bodies, logs, command lines or test artifacts.
4. Restart the worker through the normal launcher path and confirm readiness; avoid killing unrelated processes.
5. Keep credentials and case contents out of query logs and generated context files.

## Entry points
`worker/main.py`, `app/util/worker_auth.py`, `app/ui/pages/settings_page.py`, `scripts/start_idfa.ps1`, `tests/test_service_authorization_isolated.py`, `tests/test_dpapi_fail_closed.py`, `docs/verification/P01-01.md`..`P01-03.md`.

## Cheapest verification
```powershell
$env:QT_QPA_PLATFORM='offscreen'
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m pytest -p no:cacheprovider -q tests/test_service_authorization_isolated.py
```

## Stay unloaded when
The failure is a document hash mismatch on disk — use `idfa-forensic-integrity`.
