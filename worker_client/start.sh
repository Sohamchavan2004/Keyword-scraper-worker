#!/usr/bin/env bash
# Single-command launcher for Linux VPS / macOS:
# Downloads & verifies code from Server A, unzips, installs dependencies, and starts running.
# Press Ctrl+C once for graceful stop (after current keyword), twice to force quit.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/runner.py" "$@"
