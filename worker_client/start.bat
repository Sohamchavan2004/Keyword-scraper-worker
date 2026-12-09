@echo off
REM Single-command launcher for Server B:
REM Downloads & verifies code from Server A, unzips, installs dependencies, and starts running.
REM Press Ctrl+C once for graceful stop (after current keyword), twice to force quit.
python "%~dp0runner.py" %*
