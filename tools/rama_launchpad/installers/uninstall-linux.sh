#!/usr/bin/env bash
set -Eeuo pipefail
if pgrep -x RamaLaunchpad >/dev/null 2>&1; then echo "Close Rama Launchpad before uninstalling." >&2; exit 1; fi
INSTALL_DIR="${RAMA_LAUNCHPAD_INSTALL_DIR:-$HOME/.local/opt/rama-launchpad}"
BIN_DIR="$HOME/.local/bin"
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/rama-launchpad.desktop"
rm -f "$BIN_DIR/rama-launchpad" "$BIN_DIR/rama-launchpad-update" "$DESKTOP_FILE"
rm -rf "$INSTALL_DIR"
echo "Rama Launchpad application files removed. User data and repositories were not touched."
