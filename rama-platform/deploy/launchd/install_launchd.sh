#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
PYTHON="$ROOT/rama-platform/.venv/bin/python"
DEST="${HOME}/Library/LaunchAgents"
mkdir -p "$DEST"
if [ "${RAMA_LAUNCHD_INSTALL_EXTRAS:-0}" != "1" ]; then
  echo "Installing only core Rama daemon/backend agents. Set RAMA_LAUNCHD_INSTALL_EXTRAS=1 to also render optional scheduled jobs."
  names="com.rama.daemon com.rama.backend"
else
  names="com.rama.daemon com.rama.backend com.rama.backup com.rama.v4ticks com.rama.corpuswatch"
fi
for name in $names; do
  src="$ROOT/rama-platform/deploy/launchd/$name.plist"
  [ -f "$src" ] || continue
  out="$DEST/$name.plist"
  sed -e "s#@RAMA_ROOT@#$ROOT#g" -e "s#@RAMA_PYTHON@#$PYTHON#g" "$src" > "$out"
  plutil -lint "$out"
done
echo "Rendered Rama launch agents in $DEST; bootstrap them with launchctl."
