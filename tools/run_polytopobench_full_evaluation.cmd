@echo off
setlocal
python "%~dp0..\run.py" --datasets polytopobench %*
exit /b %ERRORLEVEL%
