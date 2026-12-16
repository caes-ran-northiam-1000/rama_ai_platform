# Changelog

## 0.1.0 (unreleased)

- Tauri 2 port of Rama Launchpad 3.1 (PySide6). All 29 launch cards are in the registry; the vision card ships disabled.
- `launchpad-core`: registry (bundled `apps.toml` + user overlay), dependency order and start plan (vision before the backend when enabled), HTTP probes, ownership-aware process control, settings, log rotation, redaction, port preflight, doctor report.
- GUI interpreter resolution ported from `GUI_PY_CANDIDATES`, with provenance per card.
- `rama-launchpad` CLI: `list`, `status`, `doctor`, `start`, `stop`, with `--json`.
- Desktop app: apps grid by section, core stack (background start, progress events, vision readiness wait), details drawer with redacted log tail, `stopping` state, persistent per-app errors (cleared by the next successful start), external stop with consent, settings with a doctor panel.
- Rust test suite ported from the Python tests, with fake-process fixtures (see docs/testing.md).
- CI: compile gate first, then tests on macOS and Linux, then the UI.
