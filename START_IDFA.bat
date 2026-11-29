@echo off
setlocal
set "IDFA_SKIP_PAUSE="
for %%A in (%*) do if /I "%%~A"=="-NonInteractive" set "IDFA_SKIP_PAUSE=1"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_idfa.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" if not defined IDFA_SKIP_PAUSE (
    echo.
    pause
)
exit /b %RC%
