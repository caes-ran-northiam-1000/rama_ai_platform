#!/usr/bin/env bash
set -euo pipefail

DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=1
elif [[ $# -gt 0 ]]; then
  echo "usage: rollback_data_layout.sh [--dry-run]" >&2
  exit 2
fi

if lsof -tiTCP:"${RAMA_PORT:-8798}" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Refusing rollback while Rama is running on port ${RAMA_PORT:-8798}." >&2
  exit 1
fi
if [[ -e data_failed_restructure ]]; then
  echo "Refusing to overwrite data_failed_restructure." >&2
  exit 1
fi
if [[ ! -d data ]]; then
  echo "Refusing rollback: data directory is missing." >&2
  exit 1
fi

backup="${RAMA_RESTRUCTURE_RUN:-}/rama_data_backup.tar"
if [[ -f "$backup" ]]; then
  restore_mode=backup
elif [[ -f data/archive/data_before_restructure/knowledge.sqlite3 ]]; then
  restore_mode=tree
else
  echo "Refusing rollback: set RAMA_RESTRUCTURE_RUN to the verified backup directory." >&2
  exit 1
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "DRY RUN: move data to data_failed_restructure and restore original tree from $restore_mode"
  exit 0
fi

mv data data_failed_restructure
if [[ "$restore_mode" == backup ]]; then
  mkdir data
  tar -xf "$backup" -C .
else
  mv data_failed_restructure/archive/data_before_restructure data
fi
echo "rollback restored data from $restore_mode; preserved failed tree at data_failed_restructure"
