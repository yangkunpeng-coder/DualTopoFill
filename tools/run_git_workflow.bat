@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_git_workflow.ps1"
set "DUALTOPOFILL_GIT_EXIT_CODE=%ERRORLEVEL%"
if not "%DUALTOPOFILL_GIT_EXIT_CODE%"=="0" pause
exit /b %DUALTOPOFILL_GIT_EXIT_CODE%
