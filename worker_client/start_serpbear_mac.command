#!/usr/bin/env bash
# macOS Launcher for SERPBear Modified (`serpbear_modified`)
# Double-click in Finder or run: bash worker_client/start_serpbear_mac.command
# Press Ctrl+C once for graceful stop (after current keyword), twice to force quit.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "[Error] python3 not found. Install Python 3.10+ (e.g. brew install python)."
  exit 1
fi

if [ ! -f "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ] && [ ! -f "$HOME/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]; then
  echo "[Warning] Google Chrome not found in /Applications. Please install Google Chrome for macOS."
fi

python3 "$SCRIPT_DIR/runner.py" --process-type serpbear_modified "$@"
