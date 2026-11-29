---
name: IDFA desktop QA
description: Use for PySide6 screens, actions, dialogs, layout, freezes, or dead/misleading controls in IDFA. Finds the signal, slot, service call and visible result, then exercises the actual action rather than only an internal function.
---

## Procedure
1. Locate the control in `app/ui/pages/` and follow its signal -> slot -> service call -> widget that shows the result.
2. Exercise the real action offscreen first (click/dialog accept), asserting an observable effect, not just that a method exists.
3. For a freeze, check whether work runs on the GUI thread; use the background runner and verify progress/cancel signals.
4. Capture a native Windows screenshot when visual or DPI correctness is claimed; offscreen tests alone are not visual proof.
5. Verify title-bar and dialog controls through clicks and observable effects; remove inert controls or implement their contract.

## Entry points
`app/ui/main_window.py`, `app/ui/pages/*.py`, `app/analysis/runner.py`, `tests/test_gui_*.py`, `tests/test_case_management_actions.py`.

## Cheapest verification
```powershell
$env:QT_QPA_PLATFORM='offscreen'
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m pytest -p no:cacheprovider -q tests/test_gui_quick_switcher.py tests/test_gui_case_dashboard.py
```

## Stay unloaded when
The failure is a 401/403 from the worker, not a visible widget — use `idfa-worker-access`.
