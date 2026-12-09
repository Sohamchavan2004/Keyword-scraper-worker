#!/usr/bin/env bash
# Single-command launcher for SERPBear Modified (`serpbear_modified`) on Linux VPS / macOS.
# Press Ctrl+C once for graceful stop (after current keyword), twice to force quit.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/runner.py" --process-type serpbear_modified "$@"
