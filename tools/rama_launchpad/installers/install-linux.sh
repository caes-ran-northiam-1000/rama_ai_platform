#!/usr/bin/env bash
set -Eeuo pipefail
PACKAGE_DIR="$(cd -- "$(dirname -- "$BASH_SOURCE")" && pwd)"
INSTALL_DIR="${RAMA_LAUNCHPAD_INSTALL_DIR:-$HOME/.local/opt/rama-launchpad}"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

# Validate the release descriptor before touching the installation directory.
DESCRIPTOR="$PACKAGE_DIR/RAMA-PLATFORM.json"
[[ -f "$DESCRIPTOR" ]] || { echo "Rama platform descriptor is missing; use a current release package." >&2; exit 1; }
[[ "$(uname -s)" == "Linux" ]] || { echo "This installer is only for Linux." >&2; exit 1; }
case "$(uname -m)" in
  x86_64|amd64)
    HOST_ARCH="x86_64"
    ASSET_NAME="RamaLaunchpad-linux-x64.zip"
    ;;
  aarch64|arm64)
    HOST_ARCH="arm64"
    ASSET_NAME="RamaLaunchpad-linux-arm64.zip"
    ;;
  *) echo "No Rama Launchpad Linux package is published for this CPU architecture." >&2; exit 1 ;;
esac
for expected in \
  '"schema_version": 1' \
  '"platform": "linux"' \
  "\"architecture\": \"$HOST_ARCH\"" \
  "\"asset_name\": \"$ASSET_NAME\"" \
  '"application": "RamaLaunchpad"' \
  '"updater": "rama-launchpad-update"'
do
  grep -Fq -- "$expected" "$DESCRIPTOR" || {
    echo "Package platform descriptor does not match this Linux/$HOST_ARCH host." >&2
    exit 1
  }
done

if pgrep -x RamaLaunchpad >/dev/null 2>&1; then echo "Close Rama Launchpad before installing." >&2; exit 1; fi
[[ -f "$PACKAGE_DIR/RamaLaunchpad" ]] || { echo "RamaLaunchpad binary is missing." >&2; exit 1; }
[[ -f "$PACKAGE_DIR/rama-launchpad-update" ]] || { echo "Rama updater binary is missing." >&2; exit 1; }

mkdir -p "$INSTALL_DIR" "$BIN_DIR" "$DESKTOP_DIR"
TMP_DIR="$(mktemp -d "$INSTALL_DIR/.install.XXXXXX")"
cleanup() { rm -rf "$TMP_DIR"; }
trap cleanup EXIT

install -m 0755 "$PACKAGE_DIR/RamaLaunchpad" "$TMP_DIR/RamaLaunchpad"
install -m 0755 "$PACKAGE_DIR/rama-launchpad-update" "$TMP_DIR/rama-launchpad-update"
[[ -f "$PACKAGE_DIR/uninstall.sh" ]] && install -m 0755 "$PACKAGE_DIR/uninstall.sh" "$TMP_DIR/uninstall.sh"
for name in RamaLaunchpad rama-launchpad-update uninstall.sh; do
  target="$INSTALL_DIR/$name"
  backup="$target.previous"
  if [[ -f "$target" ]]; then
    cp -p "$target" "$backup.tmp"
    mv -f "$backup.tmp" "$backup"
  fi
  mv -f "$TMP_DIR/$name" "$target"
done

ln -sfn "$INSTALL_DIR/RamaLaunchpad" "$BIN_DIR/rama-launchpad"
ln -sfn "$INSTALL_DIR/rama-launchpad-update" "$BIN_DIR/rama-launchpad-update"
cat > "$DESKTOP_DIR/rama-launchpad.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Rama Launchpad
Comment=Launch and monitor the Rama AI platform
Exec="$INSTALL_DIR/RamaLaunchpad"
Terminal=false
Categories=Development;Utility;
StartupNotify=true
EOF
chmod 0644 "$DESKTOP_DIR/rama-launchpad.desktop"
echo "Rama Launchpad installed to: $INSTALL_DIR"
echo "Launcher: $BIN_DIR/rama-launchpad"
echo "Ensure $BIN_DIR is on PATH, or launch from your desktop applications menu."
