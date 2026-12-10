#!/usr/bin/env bash
# Single-command launcher for SERPBear Modified (`serpbear_modified`) on Linux VPS / macOS.
# Automatically creates a local .venv (avoiding Ubuntu/Debian PEP 668 pip errors).
# Press Ctrl+C once for graceful stop (after current keyword), twice to force quit.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PY="$SCRIPT_DIR/.venv/bin/python"

if [ ! -x "$VENV_PY" ]; then
  if python3 -m venv "$SCRIPT_DIR/.venv" >/dev/null 2>&1; then
    echo "[Setup] Created virtual environment at $SCRIPT_DIR/.venv"
  fi
fi

if [ -x "$VENV_PY" ]; then
  exec "$VENV_PY" "$SCRIPT_DIR/runner.py" --process-type serpbear_modified "$@"
else
  exec python3 "$SCRIPT_DIR/runner.py" --process-type serpbear_modified "$@"
fi
