@echo off
setlocal DisableDelayedExpansion
powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0pack_project.ps1"
set "DUALTOPOFILL_PACK_EXIT_CODE=%ERRORLEVEL%"
echo(
if not "%DUALTOPOFILL_PACK_EXIT_CODE%"=="0" echo Packaging returned exit code %DUALTOPOFILL_PACK_EXIT_CODE%.
if /I not "%~1"=="--no-pause" pause
exit /b %DUALTOPOFILL_PACK_EXIT_CODE%
