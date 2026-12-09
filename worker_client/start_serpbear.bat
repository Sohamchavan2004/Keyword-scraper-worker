@echo off
REM Single-command launcher for SERPBear Modified (`serpbear_modified`):
REM Downloads & verifies v1.0.1+ code from the central server, unzips, installs dependencies,
REM and runs keyword checks using smart previous-rank page ordering.
REM Press Ctrl+C once for graceful stop (after current keyword), twice to force quit.
python "%~dp0runner.py" --process-type serpbear_modified %*
