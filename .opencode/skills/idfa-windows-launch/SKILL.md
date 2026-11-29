---
name: IDFA Windows launch
description: Use for setup, START_IDFA.bat, service readiness, duplicate launches, occupied ports, restart or safe shutdown in IDFA. Always tests through the normal one-click entry point on Windows.
---

## Procedure
1. Start through `START_IDFA.bat` (or the equivalent shortcut), not by running Python modules by hand.
2. Check which process owns each required service/port; verify readiness before the GUI appears and report startup failures with logs.
3. Test a second launch is rejected or reused, not started twice; stop with `STOP_IDFA.bat` and confirm no unrelated process was killed.
4. Restart and confirm the existing case and its data persist.
5. Keep the result suitable for a college demonstration: one-time dependency setup is acceptable, daily launch is one click.

## Entry points
`START_IDFA.bat`, `STOP_IDFA.bat`, `SETUP_IDFA.bat`, `scripts/start_idfa.ps1`, `scripts/stop_idfa.ps1`, `scripts/verify_environment.py`, `scripts/install_shortcuts.ps1`.

## Cheapest verification
```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" scripts/verify_environment.py
# Then, on the demonstration machine: START_IDFA.bat -> readiness -> STOP_IDFA.bat
```

## Stay unloaded when
The app already launched and a specific screen is broken — use `idfa-desktop-qa`.
