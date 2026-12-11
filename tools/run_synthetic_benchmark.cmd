@echo off
setlocal
python "%~dp0..\run.py" --datasets synthetic %*
exit /b %ERRORLEVEL%
