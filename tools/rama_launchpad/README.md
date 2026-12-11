# Rama Launchpad — Master Edition 3.0

Launch, monitor and control the whole Rama platform from one window.

## What's new in 3.0
- **Tabs**: Apps · Terminal · Settings (`Ctrl+1`, `Ctrl+L`, `Ctrl+,`). The Operations Terminal is now
  mounted and records every launch, stop, crash and model action.
- **Details drawer** (click a card, `Esc` closes): PID and ownership, uptime, restarts, last exit code,
  command, working folder, environment, URL, live log tail, copy command, open folders, truncate log.
- **Maya Data Workbench**: launch the dataset viewer/editor from the Tools section; view and edit
  selected records in its right panel or open the full record contents in its editor dialog.
- **Extended controls**: card filters (All/Running/Stopped/Problems), section filter, sort (default/name/status),
  1–5 fixed columns, light/dark theme, *Actions* menu (start/stop/restart core stack, restart running,
  export status JSON, select models), per-app **auto-restart after crash** (rate limited).
- **Settings** (saved to `~/.rama_launchpad/settings.json`): refresh interval, probe timeout, graceful-stop wait,
  restart pause, browser auto-open, confirmations, animations, log retention, tail length.
- **Safer stopping**: Stop only affects processes Launchpad started (or launchd services). Stopping
  external processes is opt-in, exact-match (script/module name or curated pattern), and confirmed.
- **User registry overlay** `~/.rama_launchpad/apps.json` — hide, override or add apps without editing code:

  ```json
  {"hidden": ["slm"],
   "overrides": {"rcs": {"name": "Coffee", "env": {"DEBUG": "1"}}},
   "add": [{"key": "tool", "name": "My Tool", "kind": "app", "section": "Tools",
            "cmd": ["python3", "tool.py"], "cwd": "~/code/tool"}]}
  ```
  `~` and `${ROOT}` are expanded; bad entries are reported in Settings, never fatal.
- Built-in registry no longer contains machine-specific paths (they resolve from `~/Desktop`; missing ones show
  "setup needed").

## Fixed
- Status refresh and model actions never ran (`pool.shutdown` was tested instead of called).
- Missing `import shutil` froze every card; one failing card can no longer blank the others.
- Dead `setup()`/duplicate `is_running`, unmounted terminal, card menu calling a missing method.
- Text export wrote literal `\n`; log search treated `%`/`_` as wildcards; tailer lost early lines and split
  partial lines; SQLite handles leaked; unsafe AppleScript quoting; bare `background: transparent` rule
  overriding every button background.
- Probes now run in parallel and process discovery uses one cached `ps` snapshot.

## Layout
- `core/` (no Qt): `settings.py`, `appstore.py`, `procs.py`, `probes.py`, `launchd.py`
- `ui/window.py` (controller), `ui/panels.py` (drawer, settings), `ui/widgets/*`, `ui/registry.py`
- `terminal/`: structured events, SQLite store (WAL, pruned), file tailer, terminal widget
- `ui/legacy_window.py`: import shim kept for compatibility

## Run
Python 3.10+, `python -m pip install -r tools/rama_launchpad/requirements.txt`, then
`python tools/rama_launchpad/main.py` from the repository root. Use **Start core stack**
to start the daemon, load the model from the same config used by the backend, and start
the configured local vision model, V5 backend and frontend, in dependency order. The daemon
and model must report ready first; when local vision is enabled, its health endpoint must be
ready before the backend launches. Core services use this checkout's
`rama-platform/.venv`; Launchpad does not delegate the daemon to a machine-wide LaunchAgent
that may point at another checkout.
Set `RAMA_ROOT=/path/to/rama` if root discovery fails; `RAMA_CONFIG` and `RAMA_GENERATION_CONCURRENCY`
choose the backend profile. Tests: `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -t .`

Launchpad-started apps keep running after the window closes (own process group). **Core Runtime**
contains the active daemon, model, optional local vision service, backend, and V5 frontend. **Old Frontends** contains link-only
historical UIs; it does not start or restart a server. Optional desktop apps and tools remain in
their own sections. The active V5 backend and frontend use ports `:8798` and `:5173`.
The Rama Shell V5 and platform modules are not bundled and must remain available.

## Operations Terminal
Events persist in `~/.rama_launchpad/logs/operations.sqlite3`. The terminal tails
existing `*.log` files in Launchpad's log directory and supports text, source and
severity filters, pause/resume, follow mode, and JSON/CSV/TXT export. Its command
input deliberately supports safe UI built-ins only; arbitrary shell execution is
disabled.

## Portability notes
The source archive includes machine-specific absolute paths for some registered
apps. Review the `APPS` registry in `rama_launchpad_core/ui/legacy_window.py`
before using those entries on another machine. The original Rama Shell V5 and
platform modules are not bundled in this archive and must remain available.
Not every item from the earlier 50-feature roadmap is implemented in this build.
