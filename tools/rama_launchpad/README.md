# Rama Launchpad — Master Edition 3.1

Launch, monitor and control the whole Rama platform from one window, or from the command line.

## What's new in 3.1
- **Headless CLI**: `python main.py list`, `status [KEY…] [--json]`, `start KEY`, `stop KEY --external --yes`.
  Same registry, probes and preflight checks as the GUI; no window is opened.
- **Port conflicts are caught before launch**: a spec with `"port"` is refused with the holder's PID when
  that port is already taken. The core services declare their ports (8798, 5173, 8799).
- **Startup dependencies**: specs can declare `"depends_on": [...]`. Unknown keys and cycles are reported
  (overlay warnings), and `start_order()` gives a valid start order. Built-in: platform → loadmodel,
  frontend → platform.
- **Identity-checked force kill**: a process is SIGKILLed only if the PID still has the same start time it
  had when Launchpad sent TERM, so PID reuse cannot hit an unrelated process.
- **Log rotation**: `<key>.log` rotates to `.1`–`.3` once it passes 5 MB, checked at each launch.
- **Safer AppleScript**: the Terminal launcher quotes arguments with `shlex` and escapes newlines, so no
  value can break out of the AppleScript string.
- **Stricter overlay validation**: `~/.rama_launchpad/apps.json` entries go through the same validator
  (`core/specs.py`) as the built-in registry.
- Literal process patterns are escaped (`re.escape`), so `studio.py` no longer matches `studioXpy`.
  Curated regex patterns are unchanged.
- Packaging: `pyproject.toml` (`pip install -e .`), GitHub Actions CI (Python 3.10/3.12/3.13, ruff, tests).
  Lint is clean under the ruff config in `pyproject.toml`.

## What's new in 3.0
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
Python 3.10+. From this directory: `python -m pip install -e ".[dev]"` (or `-r requirements.txt` for the GUI
alone), then `python main.py` to open the window, or `python main.py --help` for the CLI. Use **Start core stack**
to start the daemon, load the model from the same config used by the backend, and start
the configured local vision model, V5 backend and frontend, in dependency order. The daemon
and model must report ready first; when local vision is enabled, its health endpoint must be
ready before the backend launches. Core services use this checkout's
`rama-platform/.venv`; Launchpad does not delegate the daemon to a machine-wide LaunchAgent
that may point at another checkout.
Set `RAMA_ROOT=/path/to/rama` if root discovery fails; `RAMA_CONFIG` and `RAMA_GENERATION_CONCURRENCY`
choose the backend profile. Tests: `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -t .`

### Stopping external processes
Launchpad only ever signals processes it started, plus launchd services it manages. Stopping a process it
did not start needs both:
1. the app to allow it: either the global Settings option *Allow stopping processes Launchpad did not start*,
   or a per-app `"external_stop": true` flag. The core services (Runtime Daemon, Rama V5 Backend, Rama V5 frontend)
   carry that flag, so they can be stopped even when the global option is off; every other app needs the
   global option; and
2. a confirmation, unless *Always confirm before doing so* is turned off.

The CLI's `stop --external` needs `--yes` for the same reason.

Launchpad-started apps keep running after the window closes (own process group). **Core Runtime**
contains the active daemon, model, optional local vision service, backend, and V5 frontend. **Old Frontends** contains link-only
historical UIs; it does not start or restart a server. Optional desktop apps and tools remain in
their own sections. The active V5 backend and frontend use ports `:8798` and `:5173`.
The Rama Shell V5 and platform modules are not bundled and must remain available.

## Command line
```
python main.py list
python main.py status --json
python main.py start platform
python main.py stop daemon --external --yes
```
`start` detaches the process; its output goes to the app's log in the Launchpad log directory.

## Operations Terminal
Events persist in `~/.rama_launchpad/logs/operations.sqlite3`. The terminal tails
existing `*.log` files in Launchpad's log directory and supports text, source and
severity filters, pause/resume, follow mode, and JSON/CSV/TXT export. Its command
input deliberately supports safe UI built-ins only; arbitrary shell execution is
disabled.

## Windows and Linux desktop support

Launchpad's owned-process manager now has platform-specific process discovery and
shutdown behavior for Windows and POSIX hosts. Windows uses a PowerShell
`Win32_Process` snapshot, creation-time identity checks, process groups and
`taskkill /T` escalation for processes Launchpad itself started. Linux and
macOS use the POSIX process-group path. Git worktree commands preserve the
minimal environment while carrying the Windows system variables Git needs.

The desktop CI matrix runs the Launchpad lint and test suite on Ubuntu,
Windows, and macOS. A tagged release builds standalone Launchpad controller
packages for all three desktop families and attaches SHA-256 manifests to the
GitHub Release. The package is a controller: the Rama checkout, Python model
runtime, and platform services remain separate and are discovered through
`RAMA_ROOT` or the repository-root discovery logic.

### Verified desktop updates

Use the published `SHA256SUMS.txt` entry for the exact asset you downloaded.
The updater validates the GitHub asset host, blocks untrusted redirects,
downloads into a temporary file, checks the expected SHA-256, and atomically
stages the package only after a successful match:

```sh
rama-launchpad-update verify --path ./RamaLaunchpad.zip --sha256 <64-character-sha256>
rama-launchpad-update stage --url <github-release-asset-url> --manifest-url <github-release-SHA256SUMS.txt-url> --asset-name RamaLaunchpad-linux-x64.zip --destination ~/.rama_launchpad/updates/RamaLaunchpad.zip
```

Each desktop release includes both the Launchpad controller and a matching
`rama-launchpad-update` executable. To automatically select the newest stable
package for the current Windows/Linux/macOS-ARM64 host, fetch its published
checksum, verify the asset and stage it in Rama's per-user updates directory:

```sh
rama-launchpad-update update
```

To choose a beta channel or a custom staging location, use
`rama-launchpad-update update --channel beta --destination /path/to/RamaUpdate.zip`.
The updater discovers the host-matched package and checksum manifest; it does
not trust a checksum supplied by the download itself. Staging is not
installation. Review the package and use the platform's installer or a
deliberate replacement/restart step; Rama never executes a downloaded update
silently. A missing checksum is a release-quality failure, not a reason to
bypass verification.

### Portability notes

Some optional registry entries still point into the `archive/` tree or depend
on machine-specific interpreters and tools. They are resolved at startup and
show "setup needed" when unavailable. Launchd integration and the Terminal
launcher remain macOS-specific; Windows and Linux use their native terminals
and the cross-platform owned-process manager. The original Rama Shell V5 and
platform modules are not bundled inside the Launchpad controller package and
must remain available through the Rama checkout.
