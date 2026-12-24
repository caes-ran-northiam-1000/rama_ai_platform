#!/usr/bin/env bash
set -Eeuo pipefail
PACKAGE_DIR="$(cd -- "$(dirname -- "$BASH_SOURCE")" && pwd)"
APP_DIR="${RAMA_LAUNCHPAD_APP_DIR:-$HOME/Applications/RamaLaunchpad.app}"
MACOS_DIR="$APP_DIR/Contents/MacOS"
if command -v lsof >/dev/null 2>&1 && lsof -t "$APP_DIR/Contents/MacOS/RamaLaunchpad" >/dev/null 2>&1; then echo "Close Rama Launchpad before installing." >&2; exit 1; fi
[[ -f "$PACKAGE_DIR/RamaLaunchpad" ]] || { echo "RamaLaunchpad binary is missing." >&2; exit 1; }
[[ -f "$PACKAGE_DIR/rama-launchpad-update" ]] || { echo "Rama updater binary is missing." >&2; exit 1; }
mkdir -p "$MACOS_DIR"
for name in RamaLaunchpad rama-launchpad-update; do
  source="$PACKAGE_DIR/$name"
  target="$MACOS_DIR/$name"
  if [[ -f "$target" ]]; then cp -p "$target" "$target.previous"; fi
  install -m 0755 "$source" "$target"
done
[[ -f "$PACKAGE_DIR/uninstall.sh" ]] && install -m 0755 "$PACKAGE_DIR/uninstall.sh" "$MACOS_DIR/uninstall.sh"
cat > "$APP_DIR/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Rama Launchpad</string>
<key>CFBundleDisplayName</key><string>Rama Launchpad</string>
<key>CFBundleIdentifier</key><string>ai.rama.launchpad</string>
<key>CFBundleExecutable</key><string>RamaLaunchpad</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>12.0</string>
</dict></plist>
PLIST
echo "Rama Launchpad installed to: $APP_DIR"
echo "Open the application in Finder. The updater helper is in Contents/MacOS."
