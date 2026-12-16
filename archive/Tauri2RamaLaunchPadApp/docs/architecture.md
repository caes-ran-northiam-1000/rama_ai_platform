# Architecture

- `crates/launchpad-core`: registry, deps, probes, process ownership, status, settings, logs, redaction. No Tauri.
- `crates/launchpad-cli`: `rama-launchpad`, a thin front door over the core.
- `src-tauri`: Tauri 2 shell. One mutex guards state. A ticker thread ticks the process manager, auto-restarts opted-in apps, and emits a `snapshot` event.
- `ui`: React + TypeScript + Vite. Reads snapshots and calls typed commands in `src/ipc/commands.ts`.

Stop path: a stop sets the app to `stopping` (TERM sent, grace running); the ticker escalates to KILL after the grace period. Start path: the port preflight runs before spawning, so a busy port is reported with its owner PID.

Not in this build yet (see the design plan, §20): tray, notifications, command palette,
sparklines, systemd and launchd service backends, ops store (SQLite), log tailer (file
watcher), Windows process groups.
