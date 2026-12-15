# Archive

Retired files retained for reference and recovery. The active Rama web product
and backend live under `rama-platform/`; active model runtime dependencies
remain at the repository root.

- `legacy-rama/` — frozen previous applications and their old runtime data.
  Launchpad and fine-tuner references were updated to use this archived path.
- `rama-intelligence/` — archived RAG clients and sidecars, still available
  through the updated Launchpad routes.
- `vector-me/` — archived vector management desktop tool, still available
  through Launchpad.
- `rama-data-workbench/` — standalone data workbench, still available through
  Launchpad.
- `runtime-data/` — prior Shelf database and pre-transfer snapshot. The
  application now uses `rama-platform/data/v5/v5_shelf_notes.sqlite3`.
- `master_qnas_de_rama.jsonl` — archived source for the retired canonical
  knowledge document; retained locally for recovery and excluded from Git.

The SQLite files contain private local data and are ignored by Git.
