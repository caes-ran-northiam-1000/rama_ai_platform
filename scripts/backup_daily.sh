#!/bin/sh
# Daily Rama backup — invoked by the com.rama.backup launchd agent
# (repo copy: rama-platform/deploy/launchd/com.rama.backup.plist).
#
# Mirrors the previous inline launchd command but adds
# ``--include-data-room`` so the knowledge corpus + feedback store
# (rama_data_room/, ~292M) are covered too. Everything else is unchanged:
# timestamped dest under ~/Backups/rama/, low CPU/IO priority.
#
# Audit OPS-001 additions:
#   - ``--root rama-platform/backend/data`` — v4 stores created when the
#     backend runs with its own data root (e.g. v4_automation.sqlite3).
#   - ``--root north`` — the gitignored research corpus (~8M).
#   - ``data/`` already covers every ``v4_*.sqlite3`` store, ``data/owis/``,
#     sydney_* stores, ``data/embeddings/`` and ``data/v4_studio/`` artifacts.
#   - All roots are also DEFAULT_ROOTS in backup_restore.py, so the explicit
#     list here is belt-and-braces for older checkouts.
#   - Model weights remain excluded by design (multi-GB; restore via the
#     model registry). See docs/runbooks/backup_restore.md.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
DEST="${BACKUP_DEST:-$HOME/Backups/rama/$(date +%Y-%m-%d-%H%M%S)}"

exec nice -n 10 /opt/anaconda3/bin/python3 \
    "$ROOT/scripts/backup_restore.py" backup \
    --dest "$DEST" \
    --root data \
    --root users \
    --root rama-platform/data \
    --root rama-platform/backend/data \
    --root rama-platform/users \
    --root .rama \
    --root north \
    --include-data-room
