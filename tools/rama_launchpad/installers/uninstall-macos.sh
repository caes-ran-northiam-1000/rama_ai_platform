#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="${RAMA_LAUNCHPAD_APP_DIR:-$HOME/Applications/RamaLaunchpad.app}"
if command -v lsof >/dev/null 2>&1 && lsof -t "$APP_DIR/Contents/MacOS/RamaLaunchpad" >/dev/null 2>&1; then echo "Close Rama Launchpad before uninstalling." >&2; exit 1; fi
rm -rf "$APP_DIR"
echo "Rama Launchpad application bundle removed. User data and repositories were not touched."
