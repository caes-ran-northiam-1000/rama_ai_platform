# Design Plan: Rama Launchpad for Tauri 2

Rust + React/TypeScript counterpart of **Rama Launchpad Master Edition 3.1** (PySide6).

- **Status:** Draft v0.1, for review before implementation
- **Source of truth:** `rama_launchpad.zip` (Python core, Qt UI, 3.1 tests)
- **Goal:** Same behavior, same look and information layout, plus the improvements in §16, on macOS first, then Linux and Windows.

---

## Contents

1. Goals, non-goals, principles
2. What exists today (baseline)
3. Architecture overview
4. Rust backend design
5. Frontend design
6. Data model: registry, overlay, settings
7. Process lifecycle and ownership
8. Health probes and status model
9. Logs, operations store, terminal
10. CLI
11. Service backends (process, launchd, systemd)
12. Security model
13. UI specification with ASCII mockups
14. Keyboard and interaction map
15. Theming and design tokens
16. Enhancements (all suggested items, placed)
17. Persistence and file layout
18. Testing strategy
19. CI/CD and release
20. Phased roadmap
21. Risks and mitigations
22. Open questions

---

## 1. Goals, non-goals, principles

### Goals
- Feature parity with 3.1: apps grid, core stack start/stop, details drawer, operations terminal, settings, registry overlay, headless CLI.
- Same visual language: white and dark themes, colored section accents, card grid, stack strip, rail filters.
- Safer by construction: only signal processes Launchpad started, identity-checked kills, redacted secrets, least-privilege Tauri capabilities.
- One registry, one core, three front doors: GUI, tray, and CLI all call the same Rust core.
- Cross-platform shell with macOS-first service integration (launchd), Linux (systemd) next, Windows later.

### Non-goals (v1)
- Running Python inside the app (the hybrid sidecar option is kept only as a fallback, see §22).
- Managing remote hosts.
- Editing model weights or Rama code. Launchpad orchestrates; it does not modify the Rama tree.

### Principles
1. **Core first:** every behavior lives in the `launchpad-core` crate. UI and CLI are thin.
2. **Ownership over guessing:** never signal a PID unless Launchpad owns it or the user explicitly allowed external stop.
3. **Data over code:** the registry is a versioned data file validated by a schema.
4. **Degrade, don't crash:** a bad entry, missing path, or failed probe becomes a visible state, never a startup failure.
5. **Keep the look:** the UI reproduces the original layout, tokens, and interaction patterns unless a change is listed in §16.

---

## 2. Baseline (what is being ported)

| Python module | Responsibility | Tauri target |
|---|---|---|
| `core/specs.py` | Registry validation | `core::registry::schema` |
| `core/appstore.py` | Built-in registry + overlay merge | `core::registry` (+ `apps.toml`) |
| `core/procs.py` | ps snapshot, ownership, launch/stop, identity kill | `core::process` |
| `core/probes.py` | HTTP/TCP readiness | `core::probe` |
| `core/deps.py` | `depends_on` validation, `start_order()` | `core::deps` |
| `core/launchd.py` | macOS LaunchAgent control | `core::service::launchd` |
| `core/osascript.py` | Terminal launcher (macOS) | `core::platform::macos_terminal` |
| `core/logs.py` | Log rotation | `core::logs` |
| `core/settings.py` | settings.json | `core::settings` |
| `core/preflight.py` | Preflight checks | `core::preflight` |
| `terminal/store.py` | SQLite event store (WAL, pruned) | `core::ops_store` (rusqlite) |
| `terminal/file_tailer.py` | Tail `*.log` | `core::tailer` (notify) |
| `cli.py` | Headless commands | `launchpad-cli` (clap) |
| `ui/window.py`, `panels.py`, `widgets/*`, `styles.py` | Qt UI | React components (§5, §13) |
| `tests/*` (4 files, ~30 KB) | Spec | Ported first, see §18 |

Notable behaviors to preserve exactly:
- Stop affects only Launchpad-started processes and launchd services it manages.
- External stop needs **both** an app flag (`external_stop` or global setting) **and** a confirmation (unless confirmations are disabled).
- Launchpad-started apps survive window close (own process group).
- Core start order: Daemon → Model → Backend → Web app; local vision health must be ready before backend launches.
- Port conflicts refuse launch and name the holder PID.
- Auto-restart after crash is rate-limited (default 5 per 5 minutes).
- Force kill only if the PID's start time still matches the one recorded at TERM.
- Log rotation at 5 MB, keep 3.
- Terminal command input supports safe built-ins only.

---

## 3. Architecture overview

```
┌────────────────────────────────────────────────────────────────────────┐
│                          Tauri 2 application                            │
│                                                                        │
│  ┌──────────────────────────┐   invoke()     ┌──────────────────────┐  │
│  │  React + TypeScript UI   │ ─────────────▶ │  commands (IPC)      │  │
│  │  (WebView)               │ ◀───────────── │  src-tauri/commands  │  │
│  │  stores, views, theme    │   events       └──────────┬───────────┘  │
│  └──────────────────────────┘                           │              │
│                                                         ▼              │
│  ┌────────────────────────────────────────────────────────────────┐    │
│  │                     launchpad-core (Rust crate)                 │    │
│  │  registry · overlay · deps · process · probe · service · logs   │    │
│  │  settings · preflight · ops_store · tailer · events · doctor    │    │
│  └───────┬───────────────────┬───────────────────┬───────────────┘    │
│          ▼                   ▼                   ▼                    │
│   OS processes         launchd / systemd     SQLite + files           │
│   (ps, signals)        (macOS / Linux)       ~/.rama_launchpad        │
└────────────────────────────────────────────────────────────────────────┘

┌──────────────────────┐        ┌──────────────────────────────────────┐
│  launchpad-cli       │ ─────▶ │ same launchpad-core crate            │
│  (clap, no window)   │        │ (no Tauri dependency)                 │
└──────────────────────┘        └──────────────────────────────────────┘
```

### Workspace layout
- `crates/launchpad-core`: pure Rust, no Tauri dependency. Unit and integration tested.
- `crates/launchpad-cli`: binary `rama-launchpad`, depends only on core.
- `src-tauri`: Tauri app, depends on core, exposes commands and events, owns the tray.
- `ui`: React + TS + Vite frontend.

Keeping core free of Tauri means the CLI and tests never need a WebView.

---

## 4. Rust backend design

### 4.1 Crate and module map

```
crates/launchpad-core/src/
  lib.rs
  error.rs            thiserror enums (LaunchError, RegistryError, …)
  registry/
    mod.rs            Registry, AppSpec, Section, Kind
    schema.rs         validation rules (mirrors specs.py)
    overlay.rs        ~/.rama_launchpad/apps.json merge
    builtin.rs        loads bundled apps.toml
  deps.rs             depends_on graph, cycle detection, start_order()
  process/
    mod.rs            ProcessManager (owns Managed children)
    table.rs          cached ps snapshot (TTL 1.5 s)
    identity.rs       lstart-based start-time identity
    ownership.rs      owned-PID registry, process group handling
    launch.rs         spawn with env, cwd, log redirection
    stop.rs           TERM → grace → identity-checked KILL
    matcher.rs        derive_pattern(), match_external() (exact + regex)
  probe.rs            HTTP/TCP probes with timeout, parallel fan-out
  service/
    mod.rs            trait ServiceBackend
    process.rs        default backend
    launchd.rs        macOS LaunchAgent (cfg(target_os = "macos"))
    systemd.rs        user units (cfg(target_os = "linux"))
  preflight.rs        port, path, interpreter, writable-dir checks
  logs.rs             rotation (5 MB, keep 3), tail utility
  tailer.rs           notify-based file tailer, rotation-aware (inode)
  ops_store.rs        SQLite: events table, WAL, prune by retention
  settings.rs         typed settings, atomic writes, .bak
  paths.rs            RAMA_ROOT discovery, data dirs
  events.rs           typed event enum + broadcast channel
  doctor.rs           environment diagnostics
  export.rs           status JSON, diagnostics bundle (redacted)
  redact.rs           secret masking for env/cmd/logs
  supervisor.rs       auto-restart with backoff and circuit breaker
  platform/
    macos_terminal.rs osascript launcher (shlex quoting, newline escaping)
```

### 4.2 Core types (sketch)

```rust
pub enum Kind { App, Web, Service, Terminal, DaemonLoad, Link }

pub struct AppSpec {
    pub key: String,
    pub name: String,
    pub glyph: String,
    pub kind: Kind,
    pub section: String,
    pub desc: String,
    pub cmd: Option<Vec<String>>,
    pub cwd: Option<PathBuf>,
    pub env: BTreeMap<String, String>,
    pub url: Option<Url>,
    pub probe: Option<Url>,
    pub port: Option<u16>,
    pub process_pattern: Option<String>,   // regex, curated only
    pub depends_on: Vec<String>,
    pub external_stop: bool,
    pub auto_restart: bool,
    pub launchd_label: Option<String>,
    pub origin: Origin,                    // Builtin | Overlay | User
}

pub enum RunState { Off, Checking, Starting, Running, Ready, Degraded, Problem, SetupNeeded }

pub struct AppSnapshot {
    pub key: String,
    pub state: RunState,
    pub text: String,                      // human label, e.g. "running · pid 4182"
    pub pids: Vec<u32>,
    pub owned: bool,
    pub uptime_s: Option<u64>,
    pub restarts: u32,
    pub last_exit: Option<i32>,
    pub latency_ms: Option<u32>,           // for sparklines (§16)
    pub circuit: CircuitState,             // Closed | Open { reason }
    pub pinned: bool,
    pub can_launch: bool,
    pub can_stop: bool,
    pub needs_external_consent: bool,
}
```

### 4.3 Command surface (Tauri IPC)

| Command | Purpose | Notes |
|---|---|---|
| `registry_list` | All apps with spec and origin | Used on startup |
| `snapshot_get` | Current `AppSnapshot` for all apps | Also pushed via events |
| `app_start(key)` | Launch one app | Runs preflight and deps first |
| `app_stop(key, opts)` | Stop; `opts.external` requires consent flag | Ownership-checked |
| `app_restart(key)` | Stop then start with restart pause | |
| `core_start` | Start core stack in `start_order()` | Emits progress events |
| `core_stop` | Stop core stack, reverse order | |
| `stop_all` | Stop everything Launchpad started | Ctrl/⌘+Shift+X |
| `restart_running` | Restart every running app | Actions menu |
| `set_pinned(key, on)` | Pin to top | Persisted |
| `settings_get` / `settings_update(patch)` | Typed settings | Atomic write |
| `overlay_get` / `overlay_validate` | Overlay status and warnings | Settings page |
| `log_tail(key, lines)` | Tail of `<key>.log` | Follow via event |
| `ops_query(filter, page)` | Operations terminal query | Paged |
| `ops_export(format, filter)` | JSON, CSV, TXT | Save dialog |
| `models_list` / `models_set(selection)` | Model folder selection | Dialog |
| `status_export` | Status JSON | Actions menu |
| `doctor_run` | Diagnostics with fixes | CLI and UI |
| `diagnostics_bundle` | Redacted zip | Settings / tray |
| `terminal_exec(line)` | Built-ins only | Allowlist in Rust |
| `open_path(kind)` | Open folder (logs, data, cwd) | Scoped |

Commands return `Result<T, CommandError>` where `CommandError` is a serializable `{ code, message, hint }`.

### 4.4 Events (Rust to UI)

| Event | Payload | When |
|---|---|---|
| `snapshot://apps` | `AppSnapshot[]` (diff-coalesced) | Each probe tick, at most every 250 ms |
| `app://event` | `OpsEvent` | Launch, stop, crash, probe failure, restart |
| `core://progress` | `{ step, total, key, status }` | During core start and stop |
| `log://append` | `{ key, lines[] }` | While the detail drawer follows a log |
| `toast://show` | `{ tone, text }` | Non-modal feedback |
| `tray://status` | `{ overall: green/amber/red }` | Health change |

---

## 5. Frontend design

### 5.1 Stack
- React 18 or 19, TypeScript strict, Vite.
- State: Zustand, one store per domain (`apps`, `settings`, `ops`, `ui`).
- Styling: CSS modules plus CSS variables generated from the token file (§15). No runtime CSS-in-JS.
- Motion: CSS transitions and `requestAnimationFrame` for the rail pill and card hover. Respect `prefers-reduced-motion`.
- Icons: none beyond glyph strings from the registry, plus a few inline SVGs (search, gear, terminal, pin).
- Tests: Vitest and Testing Library; Playwright for end-to-end on the built app.

### 5.2 Source layout

```
ui/src/
  main.tsx
  app/App.tsx                 shell: header, nav, stack strip, footer
  app/tokens.css              generated from tokens.ts
  state/apps.ts               snapshot store, selectors
  state/settings.ts
  state/ops.ts
  state/ui.ts                 filter, query, sort, section, drawer, page
  ipc/commands.ts             typed wrappers around invoke()
  ipc/events.ts               typed listeners
  views/AppsView.tsx          toolbar + grid + drawer
  views/TerminalView.tsx      operations terminal
  views/SettingsView.tsx
  components/Card.tsx
  components/StackStrip.tsx
  components/Rail.tsx         sliding pill segmented control
  components/Drawer.tsx
  components/StatusDot.tsx
  components/Toast.tsx
  components/Dialog.tsx       confirm, models picker
  components/Menu.tsx         Actions menu, card context menu
  components/CommandPalette.tsx
  components/DepGraph.tsx
  theme/tokens.ts
  theme/useTheme.ts
```

### 5.3 Data flow
- On startup: `registry_list` and `snapshot_get`, then subscribe to `snapshot://apps`.
- Store updates are keyed by app key, so a card re-renders only when its own snapshot changes.
- The grid uses windowed rendering only when app count exceeds ~80; below that, plain render.
- Filters, search, and sort are pure selectors over the store, so they never trigger IPC.

---

## 6. Data model

### 6.1 Registry (`apps.toml`, bundled)

Each entry is validated by the same schema as the overlay.

```toml
schema_version = 1

[[app]]
key      = "daemon"
name     = "Runtime Daemon"
glyph    = "⚙"
kind     = "service"
section  = "Core Runtime"
desc     = "Model runtime daemon that serves the loaded models."
cmd      = ["${ROOT}/rama-platform/.venv/bin/python", "-m", "rama_daemon"]
cwd      = "${ROOT}/rama-platform"
probe    = "http://127.0.0.1:8799/health"
port     = 8799
external_stop = true
launchd_label = "com.rama.daemon"

[[app]]
key        = "platform"
name       = "Rama V5 Backend"
kind       = "web"
section    = "Core Runtime"
cmd        = ["${ROOT}/rama-platform/.venv/bin/python", "main.py"]
url        = "http://127.0.0.1:8798"
port       = 8798
depends_on = ["loadmodel"]
external_stop = true
```

Placeholders: `${ROOT}`, `${DATA}`, `~`. Resolved at load. An unresolved path sets `RunState::SetupNeeded`, not a load error.

### 6.2 User overlay (`~/.rama_launchpad/apps.json`)

Unchanged from 3.x so existing users keep their files:

```json
{"hidden": ["slm"],
 "overrides": {"rcs": {"name": "Coffee", "env": {"DEBUG": "1"}}},
 "add": [{"key": "tool", "name": "My Tool", "kind": "app", "section": "Tools",
          "cmd": ["python3", "tool.py"], "cwd": "~/code/tool"}]}
```

Merge rules (same as 3.x): `hidden` removes, `overrides` patch fields, `add` appends with a unique key. Errors are collected, never fatal, and shown in Settings.

### 6.3 Settings (`~/.rama_launchpad/settings.json`)

| Key | Default | Range |
|---|---|---|
| `probe_interval_s` | 2.0 | 0.5 to 60 |
| `probe_timeout_ms` | 800 | 100 to 5000 |
| `open_browser_timeout_s` | 120 | 10 to 600 |
| `stop_grace_s` | 5.0 | 0.5 to 30 |
| `restart_delay_s` | 1.0 | 0 to 30 |
| `autorestart_max` | 5 | 1 to 20 per 5 min |
| `tail_lines` | 300 | 50 to 5000 |
| `log_retention_rows` | 100000 | 1000 to 1000000 |
| `allow_external_stop` | false | bool |
| `confirm_external_stop` | true | bool |
| `auto_open_browser` | true | bool |
| `confirm_destructive` | true | bool |
| `animations` | true | bool |
| `theme` | `"light"` | `light`, `dark`, `system` |
| `columns` | 3 | 1 to 5 |
| `sort` | `"default"` | default, name, status |
| `show_section` | true | bool |
| `profile` | `"default"` | profile name (§16) |

Writes are atomic: write to `settings.json.tmp`, fsync, rename, and keep the previous file as `settings.json.bak`. A corrupt file is reported in Settings and the `.bak` is offered for restore; it is never silently discarded.

---

## 7. Process lifecycle and ownership

### 7.1 Ownership record

Every process Launchpad starts gets an entry:

```rust
struct Owned {
    pid: u32,
    pgid: u32,                 // own process group (setpgid)
    started_at: SystemTime,    // our launch time
    start_identity: String,    // `ps -o lstart= -p PID` at spawn
    log_path: PathBuf,
    key: String,
}
```

The owned set lives in memory and is mirrored to `~/.rama_launchpad/owned.json` so a restarted Launchpad can re-adopt children it still owns (matched by PID plus identity). This closes a gap in 3.x, where a relaunch loses ownership.

### 7.2 Launch sequence

```
app_start(key)
  ├─ validate spec (schema + SetupNeeded check)
  ├─ resolve deps  ─▶ for each dep not Ready: app_start(dep) and wait for ready probe
  ├─ preflight     ─▶ port free? (else refuse, name holder PID), cwd exists, cmd resolvable
  ├─ rotate log    ─▶ if > 5 MB
  ├─ spawn         ─▶ setpgid(0,0), env merged, stdout/stderr → <key>.log
  ├─ record Owned  ─▶ pid, pgid, start identity
  ├─ state Starting
  ├─ readiness     ─▶ probe until ready or open_browser_timeout_s
  ├─ state Ready   ─▶ optional open URL if auto_open_browser
  └─ emit events at each step
```

### 7.3 Stop sequence

```
app_stop(key, external=false)
  ├─ resolve target PIDs
  │     owned: from Owned set
  │     external: only if allow_external_stop || spec.external_stop, AND confirmed
  ├─ SIGTERM the process group
  ├─ wait stop_grace_s, polling identity
  ├─ for each still-alive PID:
  │     recheck start identity == recorded identity   (PID reuse guard)
  │     if equal: SIGKILL
  │     if different: skip and log "pid reused, not killed"
  └─ update state, emit event
```

### 7.4 Crash supervision and circuit breaker

Auto-restart with backoff, replacing the fixed 3.x rate limit:

- Attempt delays: `restart_delay_s`, then 2×, 4×, 8×, capped at 60 s.
- Limit: `autorestart_max` attempts within 5 minutes.
- When exceeded the circuit **opens**: auto-restart stops, the card shows a Problem badge with the reason (e.g., "crashed 5× in 5 min, last exit 1"), and a notification fires. A manual Start closes the circuit.

### 7.5 Core stack orchestration

`core_start` uses the `depends_on` graph:

```
daemon ─▶ loadmodel ─▶ vision (if enabled, must be ready) ─▶ platform ─▶ frontend
```

The GUI shows each step in the strip with progress (§13.2). A failed step stops the sequence, leaves earlier steps running, and offers "Retry step" or "Stop core".

---

## 8. Health probes and status model

### 8.1 Probe types
- **HTTP:** GET `probe` or `url`, expect 2xx or 3xx, timeout `probe_timeout_ms`.
- **TCP:** connect to `port` (used for services with no HTTP health).
- **Process:** alive by owned PID or by external match.
- **launchd:** `launchctl print` state, macOS only.

### 8.2 Status derivation

| Condition | RunState | Dot color | Label example |
|---|---|---|---|
| No process, no port | Off | dim | "stopped" |
| Process alive, probe pending | Starting | warn, pulsing | "starting…" |
| Process alive, probe ok | Ready | up | "ready · 127.0.0.1:8798" |
| Process alive, probe failing | Degraded | warn | "running, not responding" |
| Crashed, circuit closed | Problem | err | "exited 1 · restart 2/5" |
| Circuit open | Problem | err | "crash loop, auto-restart paused" |
| Spec path missing | SetupNeeded | dim | "setup needed" |
| External process found | Running (external) | up, outlined | "running · external pid 812" |

Probes run in parallel with one shared `ps` snapshot per tick (as in 3.x). A probe failure never blanks other cards.

---

## 9. Logs, operations store, terminal

### 9.1 Logs
- Per-app `<key>.log` under the log dir, rotated at 5 MB, keep 3 (`.1` to `.3`).
- Rotation checked at launch and by the tailer (inode change), fixing the 3.x stale-tail gap.

### 9.2 Operations store (SQLite, WAL)

```sql
CREATE TABLE events (
  id        INTEGER PRIMARY KEY,
  ts        INTEGER NOT NULL,        -- unix ms
  source    TEXT NOT NULL,           -- app key or 'launchpad'
  kind      TEXT NOT NULL,           -- launch|stop|crash|probe|restart|circuit|log|model|...
  severity  TEXT NOT NULL,           -- info|warn|error
  message   TEXT NOT NULL,
  data      TEXT                     -- JSON, redacted
);
CREATE INDEX events_ts ON events(ts);
CREATE INDEX events_src ON events(source, ts);
```

Pruned to `log_retention_rows`. Every structured event in §4.4 is written here, making this the single audit trail.

### 9.3 Terminal view
- Sources: events from the store plus tailed `*.log` lines.
- Filters: text, source, severity.
- Controls: pause/resume, follow, export JSON/CSV/TXT.
- Command input: built-ins only. Allowlist: `help`, `clear`, `filter <text>`, `source <key>`, `severity <level>`, `follow on|off`, `export <fmt>`, `status`. Anything else gets "not a built-in". Enforced in Rust (`terminal_exec`), not only the UI.

---

## 10. CLI

Binary `rama-launchpad`, clap-based. The GUI is the default when no subcommand is given.

```
rama-launchpad                         open the window
rama-launchpad list [--json]
rama-launchpad status [KEY…] [--json]
rama-launchpad start KEY [--wait]
rama-launchpad stop KEY [--external --yes]
rama-launchpad restart KEY
rama-launchpad core start|stop|status
rama-launchpad stop-all [--yes]
rama-launchpad logs KEY [--lines N] [--follow]
rama-launchpad ops [--source K] [--severity S] [--export json|csv|txt]
rama-launchpad settings get|set KEY [VALUE]
rama-launchpad doctor [--fix-hints]
rama-launchpad export status|diagnostics [--out PATH]
rama-launchpad completions bash|zsh|fish
rama-launchpad --profile NAME …
```

Rules:
- Every command supports `--json` (3.x only had it for status).
- Exit codes: 0 ok, 1 general error, 2 usage, 3 refused (port conflict, consent needed), 4 timeout, 5 not ready.
- `start` detaches by default; `--wait` blocks until Ready or timeout.
- Same registry, probes, and preflight as the GUI, because the code is the same crate.

---

## 11. Service backends

```rust
pub trait ServiceBackend: Send + Sync {
    fn name(&self) -> &'static str;
    fn available(&self) -> bool;
    fn start(&self, spec: &AppSpec) -> Result<Started, LaunchError>;
    fn stop(&self, spec: &AppSpec) -> Result<(), LaunchError>;
    fn status(&self, spec: &AppSpec) -> Result<ServiceStatus, LaunchError>;
}
```

| Backend | Platform | Mechanism | Notes |
|---|---|---|---|
| `process` | all | direct spawn, process group | default, equals 3.x behavior |
| `launchd` | macOS | `launchctl bootstrap/bootout/print` on a LaunchAgent plist | Only for specs with `launchd_label`; plist generated into `~/Library/LaunchAgents` |
| `systemd` | Linux | user units via `systemctl --user` | Planned in phase 5 |
| `task` | Windows | Task Scheduler or detached process | Later; process backend is the fallback |

Selection: per spec, `service = "auto" | "process" | "launchd" | "systemd"`. `auto` picks the native manager if the spec has its label, otherwise `process`. Launchd specs are skipped with a clear note on non-macOS platforms, as today.

Important fix carried from the README: core services use **this checkout's** `rama-platform/.venv`, never a machine-wide LaunchAgent pointing elsewhere. The launchd backend verifies the plist's program path matches the resolved `${ROOT}` and warns on mismatch.

---

## 12. Security model

### 12.1 Tauri capabilities
- No broad `shell:allow-execute`. The Rust core spawns processes directly; the webview gets no shell permission.
- `fs` scope limited to `${DATA}`, the log dir, and the resolved `${ROOT}` read-only paths for "open folder".
- `dialog` used only for save/open dialogs initiated by the user.
- `notification` and `autostart` plugins with explicit capability entries.
- CSP set strict: `default-src 'self'`; no remote scripts; `connect-src` limited to `ipc:` and `http://127.0.0.1:*` for the probe previews only if needed.

### 12.2 Process and input safety
- Commands are argv arrays, never shell strings. Shell interpretation is never used.
- `process_pattern` (regex) allowed only from the bundled registry. Overlay entries get exact-token matching only; a bad regex is a validation error.
- AppleScript (macOS Terminal launcher): arguments quoted with shlex semantics, newlines escaped, no string concatenation of untrusted values.
- `terminal_exec` allowlist enforced in Rust.

### 12.3 Secret handling
- Redaction of env values where the key matches `KEY|TOKEN|SECRET|PASS|PASSWORD|AUTH|COOKIE|PRIVATE` (case-insensitive), in the details drawer, copy-command output, exports, diagnostics bundles, and log display.
- Log content is also scanned for `Bearer …` and `sk-…`-like patterns and masked in views and exports (raw log files on disk are untouched).

### 12.4 Files and permissions
- `~/.rama_launchpad` created `0700`. Settings, overlay, and store `0600`.
- Diagnostics bundles are redacted by default; an "include raw logs" option shows a warning.

---

## 13. UI specification with ASCII mockups

The layout follows the 3.1 window: a header with title, summary, stack strip, and nav; a page with toolbar, card grid, and side drawer; and a footer status line.

Legend used below:
- `●` up, `◐` starting, `●` (warn color in UI), `○` off, `⚠` problem. Actual colors come from §15.
- `[ ]` buttons, `< >` rail segments, `▾` menu.

### 13.1 Main window: Apps page (light theme, default)

Reference: 3.1 header, stack strip, filter rail, section and sort controls, card grid, footer.

```
┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│ ● ● ●                          Rama Launchpad                                    ⌘1 ⌘L ⌘,   │
├────────────────────────────────────────────────────────────────────────────────────────────────┤
│  Rama Launchpad                                                                                │
│  4 of 4 core services ready · 9 running · 3 stopped · 1 problem                                │
│                                                                                                │
│  ┌──────────────────────────────────────────────────────────┐   ┌───────────────────────────┐  │
│  │ Stack  ●Daemon ──▶ ●Model ──▶ ●Backend ──▶ ●Web app     │   │  Apps   Terminal  Settings │  │
│  └──────────────────────────────────────────────────────────┘   └───────────────────────────┘  │
├────────────────────────────────────────────────────────────────────────────────────────────────┤
│  [🔍 Search apps…                  ✕]  ( All │ Running │ Stopped │ Problems )  [Section ▾]  │
│                                                       [Sort: default ▾]  [▶Core] [■Core]       │
│                                                       [↻Restart running] [■ All]  [Actions ▾]  │
├────────────────────────────────────────────────────────────────────────────────────────────────┤
│  CORE RUNTIME                                                                                  │
│  ┌────────────────────────┐  ┌────────────────────────┐  ┌────────────────────────┐            │
│  │ ⚙  Runtime Daemon   ☆ │  │ ◈  Model Loader    ☆  │  │ ◆  Rama V5 Backend  ☆ │            │
│  │ ●  ready · :8799       │  │ ●  loaded · 2 models   │  │ ●  ready · :8798       │            │
│  │ [model] [:8799]        │  │ [model]                │  │ [web + browser] [:8798]│            │
│  └────────────────────────┘  └────────────────────────┘  └────────────────────────┘            │
│  ┌────────────────────────┐  ┌────────────────────────┐                                        │
│  │ ◇  V5 Frontend      ☆ │  │ ▣  Vision (local)   ☆  │                                        │
│  │ ●  ready · :5173       │  │ ○  off                 │                                        │
│  │ [web + browser] [:5173]│  │ [background]           │                                        │
│  └────────────────────────┘  └────────────────────────┘                                        │
│                                                                                                │
│  APPLICATIONS                                                                                  │
│  ┌────────────────────────┐  ┌────────────────────────┐  ┌────────────────────────┐            │
│  │ ✎  Studio           ☆ │  │ ▤  Data Workbench   ☆  │  │ ✉  Mail Assist     ☆  │            │
│  │ ○  stopped             │  │ ⚠  exited 1 · 2/5      │  │ ○  setup needed        │            │
│  │ [GUI app]              │  │ [GUI app]              │  │ [GUI app]              │            │
│  └────────────────────────┘  └────────────────────────┘  └────────────────────────┘            │
│                                                                                                │
├────────────────────────────────────────────────────────────────────────────────────────────────┤
│  Probes 1.2 s ago · 1 problem · Launchpad owns 6 processes                 Ready · v4.0.0      │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
```

Card anatomy (74 px tall in 3.1, shown larger here):

```
┌─────────────────────────────────┐
│ ◧ glyph  Name                ☆ │  ← accent-tinted glyph chip, name, pin toggle
│          ● status text          │  ← state dot + live status (wraps)
│ [kind chip]  [:port chip]       │  ← kind label and port
└─────────────────────────────────┘
  ↑ left accent rail = section color (§15)
```

### 13.2 Core stack strip, detailed states

The 3.1 strip shows four core stages. Each stage is a pill with a state dot. During a start sequence the active stage pulses and the connector line fills.

```
Idle:
  ○ Daemon ─── ○ Model ─── ○ Backend ─── ○ Web app

Starting:
  ◐ Daemon ─── ○ Model ─── ○ Backend ─── ○ Web app
       (loading…)

Mid-sequence:
  ● Daemon ━━━ ◐ Model ─── ○ Backend ─── ○ Web app
                 (loading 2 models, 14 s)

Failure:
  ● Daemon ━━━ ● Model ━━━ ⚠ Backend ─── ○ Web app
                            (vision not ready: :8801)
                            [Retry step]  [Stop core]
```

### 13.3 Details drawer (click a card, Esc closes)

Right-hand side panel, as in 3.1. Width about 40 percent, resizable splitter.

```
┌─────────────────────────────────────────────────┐
│ ◇  V5 Frontend                          [✕]     │
│ Web UI for the V5 backend.                      │
│                                                 │
│ ● ready · http://127.0.0.1:5173                 │
│                                                 │
│ [ Open ]  [ Restart ]  [ Stop ]  [ Launch ]     │
│                                                 │
│ ── STATUS ─────────────────────────────────     │
│ PID          4411  (owned)                     │
│ Uptime       2h 13m                             │
│ Restarts     0                                  │
│ Last exit    —                                  │
│ Latency      ▁▂▁▁▂▂▁▁▁▂▁▁▁▁▂▁▁▁▂  12 ms        │ ← §16 sparkline
│                                                 │
│ ── CONFIG ─────────────────────────────────     │
│ Kind         web · Core Runtime                 │
│ URL          http://127.0.0.1:5173              │
│ Working dir  …/rama-platform/frontend   [Open]  │
│ Command      npm run dev -- --port 5173 [Copy]  │
│ Env          NODE_ENV=development               │
│              VITE_API=http://127.0.0.1:8798     │
│                                                 │
│ ☐ Restart automatically after a crash           │
│                                                 │
│ ── LOG TAIL ───────────────────  ☑ Follow      │
│ │ [vite] ready in 412 ms                       │ │
│ │ [vite] Local: http://127.0.0.1:5173          │ │
│ │ GET /api/health 200                          │ │
│ └──────────────────────────────────────────────┘ │
│ [Open log] [Truncate log] [Open folders ▾]      │
└─────────────────────────────────────────────────┘
```

Secret values in `Env` show as `TOKEN=••••••` (§12.3).

### 13.4 Card context menu (right-click)

```
┌──────────────────────────┐
│ Launch / Start           │
│ Restart                  │
│ Stop                     │
│ ──────────────────────── │
│ Pin to top               │
│ Open details             │
│ Copy command             │
│ Open folder              │
│ ──────────────────────── │
│ Stop external process…   │  ← only if allowed; opens confirm
└──────────────────────────┘
```

### 13.5 Actions menu (toolbar `Actions ▾`)

```
┌────────────────────────────────┐
│ Start core stack               │
│ Stop core stack                │
│ Restart running apps           │
│ Stop all started by Launchpad  │
│ ─────────────────────────────  │
│ Select models to load…         │
│ Export status (JSON)           │
│ Export diagnostics (zip)       │
│ ─────────────────────────────  │
│ Run doctor…                    │
└────────────────────────────────┘
```

### 13.6 Confirmation dialog (external stop)

```
┌───────────────────────────────────────────────────────┐
│  Stop a process Launchpad did not start?              │
│                                                       │
│  Runtime Daemon matches pid 812                       │
│  python -m rama_daemon --port 8799                    │
│                                                       │
│  Launchpad will send TERM, then KILL after 5 s if     │
│  the process is still running and unchanged.          │
│                                                       │
│  ☐ Don't ask again for this app                       │
│                                                       │
│                        [ Cancel ]   [ Stop process ]  │
└───────────────────────────────────────────────────────┘
```

### 13.7 Model picker (Actions → Select models to load)

```
┌───────────────────────────────────────────────────┐
│ Select Models to Load                       [✕]   │
│ Checked folders are loaded into the runtime daemon.│
│                                                   │
│  [x] qwen-vl-7b        ~/models/qwen-vl-7b  4.1 GB│
│  [x] rama-base-v5      ~/models/rama-v5     12 GB │
│  [ ] experimental-moe  ~/models/moe-x      38 GB  │
│  [ ] old-embedder      ~/models/emb-v1      1.2 GB│
│                                                   │
│  [Browse folder…]                     2 selected   │
│                                 [ Cancel ] [ OK ] │
└───────────────────────────────────────────────────┘
```

### 13.8 Terminal page (operations)

Tab "Terminal", `Ctrl/⌘+L`.

```
┌────────────────────────────────────────────────────────────────────────────────────────────┐
│  Operations Terminal                                              ⏸ Pause   ☑ Follow     │
│  [ filter text…                  ]  [source: all ▾]  [severity: all ▾]   [Export ▾]        │
├────────────────────────────────────────────────────────────────────────────────────────────┤
│ 14:02:11  INFO   daemon     launch   pid 4102 started                                       │
│ 14:02:13  INFO   loadmodel  model    loaded rama-base-v5 (12 GB)                            │
│ 14:02:19  INFO   platform   probe    ready http://127.0.0.1:8798                            │
│ 14:02:24  INFO   frontend   launch   pid 4411 started                                       │
│ 14:03:50  WARN   vision     probe    timeout after 800 ms (retrying)                        │
│ 14:04:02  ERROR  workbench  crash    exited 1 · restart 1/5 in 2 s                          │
│ 14:04:04  INFO   workbench  restart  pid 4520 started                                       │
│ 14:05:10  ERROR  workbench  circuit  crash loop: paused auto-restart                        │
│                                                                                            │
├────────────────────────────────────────────────────────────────────────────────────────────┤
│ rl> status                                                                                  │
│ daemon ready · platform ready · frontend ready · workbench problem                          │
│ rl> _                                                                                       │
└────────────────────────────────────────────────────────────────────────────────────────────┘
```

Command prompt accepts built-ins only (§9.3). Unknown input replies "not a built-in".

### 13.9 Settings page

Tab "Settings", `Ctrl/⌘+,`. Mirrors the 3.1 sections: timing, behavior, display, storage, registry overlay.

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│  Settings                                                                              │
│  Changes apply immediately and are saved to ~/.rama_launchpad/settings.json            │
│                                                                                        │
│  TIMING                                                                                │
│    Refresh every              [ 2.0  ] s                                               │
│    Health-probe timeout       [ 800  ] ms                                              │
│    Wait for readiness up to   [ 120  ] s                                               │
│    Graceful stop wait         [ 5.0  ] s                                               │
│    Restart pause              [ 1.0  ] s                                               │
│    Auto-restart limit         [ 5    ] / 5 min                                         │
│                                                                                        │
│  BEHAVIOR                                                                              │
│    [x] Open browser when a web app is ready                                            │
│    [x] Always confirm before stopping external processes                               │
│    [ ] Allow stopping processes Launchpad did not start                                │
│    [x] Animations                                                                      │
│                                                                                        │
│  DISPLAY                                                                               │
│    Theme        ( Light ▾ )        Columns  [ 3 ▾ ]        Sort  [ default ▾ ]         │
│    [x] Show section headers                                                            │
│                                                                                        │
│  STORAGE                                                                               │
│    Detail log tail            [ 300  ] lines                                           │
│    Keep terminal history      [ 100000 ] events                                        │
│    Rama root:  /Users/me/rama                                                          │
│    Logs:       ~/.rama_launchpad/logs                                                  │
│    Data:       ~/.rama_launchpad                                                       │
│                                                                                        │
│  REGISTRY OVERLAY                                                                      │
│    ⚠ 1 warning: add[2] "tool": cwd not found                                           │
│    [Edit apps.json…]  [Open data folder]  [Validate]  [Restore backup]                 │
│                                                                                        │
│  PROFILE                                                                               │
│    Active profile   ( default ▾ )   [Save as…]                                         │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### 13.10 Toasts (bottom-right, auto-dismiss)

```
                                   ┌──────────────────────────────────────┐
                                   │ ✔ Backend ready on :8798              │
                                   └──────────────────────────────────────┘
                                   ┌──────────────────────────────────────┐
                                   │ ⚠ Port 8798 is held by pid 812        │
                                   │   [Details]                          │
                                   └──────────────────────────────────────┘
```

### 13.11 Tray menu and tray status

```
Tray icon: ● green = all core ready · ◐ amber = degraded · ● red = problem

┌──────────────────────────────┐
│ Rama Launchpad — 4/4 core    │
│ ──────────────────────────── │
│ Open window                  │
│ Start core stack             │
│ Stop core stack              │
│ ──────────────────────────── │
│ Running (9)                ▸ │   ← submenu with each app, toggle
│ Problems (1)               ▸ │
│ ──────────────────────────── │
│ Settings…                    │
│ Quit Launchpad               │
└──────────────────────────────┘
```

### 13.12 Command palette (Ctrl/⌘+K)

```
┌────────────────────────────────────────────────────┐
│ > sta                                              │
├────────────────────────────────────────────────────┤
│ ▸ Start Runtime Daemon                  core       │
│   Start V5 Frontend                     core       │
│   Stop all started by Launchpad         action     │
│   Restart running apps                  action     │
│   Open Operations Terminal              view       │
└────────────────────────────────────────────────────┘
```

### 13.13 Dependency graph (Details → Dependencies, or Settings → Registry)

```
  [Runtime Daemon] ──▶ [Model Loader] ──▶ [V5 Backend] ──▶ [V5 Frontend]
         ●                   ●                ⚠                  ○
                                              │
                                  waiting on: Vision (local) :8801
                                              ○ not ready
```

### 13.14 Doctor output (CLI and UI)

```
$ rama-launchpad doctor
  ✔ Rama root found            /Users/me/rama
  ✔ data dir writable          ~/.rama_launchpad
  ✔ rama-platform/.venv        python 3.12.4
  ⚠ port 8798                  held by pid 812 (not ours)
      fix: stop it with `rama-launchpad stop backend --external --yes`, or choose another port
  ✔ launchd                    available
  ✖ overlay apps.json          line 14: unknown key "kindd"
      fix: rename to "kind"
  2 issues, 1 warning
```

### 13.15 Narrow window (responsive, below 980 px)

The rail and sort/section controls collapse into a single toolbar row. The drawer becomes a full-height overlay sheet.

```
┌──────────────────────────────────────────┐
│ Rama Launchpad                  ☰        │
│ 4/4 core · 9 running · 1 problem         │
├──────────────────────────────────────────┤
│ Stack ●D ─ ●M ─ ●B ─ ●W                  │
├──────────────────────────────────────────┤
│ [🔍 Search…         ]  [Filters ▾] [⋯]   │
├──────────────────────────────────────────┤
│ ┌──────────────────────────────────────┐ │
│ │ ⚙ Runtime Daemon              ☆     │ │
│ │ ● ready · :8799                      │ │
│ └──────────────────────────────────────┘ │
│ ┌──────────────────────────────────────┐ │
│ │ ◆ Rama V5 Backend             ☆     │ │
│ │ ● ready · :8798                      │ │
│ └──────────────────────────────────────┘ │
└──────────────────────────────────────────┘
```

### 13.16 Dark theme variant (same layout, tokens from §15)

```
┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│ ▓▓ Rama Launchpad (dark, bg #0d1117, card #1a2130)                                             │
│  ┌──────────────────────────┐ ┌────────────────────────┐ ┌────────────────────────┐            │
│  │ ⚙  Runtime Daemon     ☆ │ │ ◈  Model Loader    ☆   │ │ ◆  Rama V5 Backend  ☆ │            │
│  │ ●  ready · :8799        │ │ ●  loaded              │ │ ●  ready · :8798       │            │
│  └──────────────────────────┘ └────────────────────────┘ └────────────────────────┘            │
│   text #e6ebf5 · muted #98a3bb · up #2fbf71 · warn #f2b53d · err #ff6b7d                       │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 14. Keyboard and interaction map

| Action | macOS | Windows/Linux | Notes |
|---|---|---|---|
| Apps tab | ⌘1 | Ctrl+1 | |
| Terminal tab | ⌘L | Ctrl+L | As 3.1 |
| Settings tab | ⌘, | Ctrl+, | |
| Command palette | ⌘K | Ctrl+K | New |
| Focus search | ⌘F | Ctrl+F | Selects text, as 3.1 |
| Cards 1–9 | ⌘1–9 | Alt+1–9 | 3.1 tooltip says "press N" |
| Open details | Enter on card | Enter | Esc closes |
| Launch / start | double-click or ⌘↵ | double-click or Ctrl+Enter | |
| Stop | ⌘⌫ | Ctrl+Backspace | Confirms if external |
| Restart | ⌘R | Ctrl+R | |
| Stop all started | ⌘⇧X | Ctrl+Shift+X | As 3.1 |
| Toggle theme | ⌘⇧T | Ctrl+Shift+T | New |
| Filter All / Running / Stopped / Problems | ⌘⌥1–4 | Ctrl+Alt+1–4 | New, avoids clash with tabs |

Interactions:
- Hover reveals the card's full tooltip, with the same text as 3.1.
- Drag cards to reorder within a section (persisted as manual order), optional.
- Pin toggles move a card to a "Pinned" section at the top, accent `#f0ad4e`.
- Empty search state: "Nothing matches. Clear the search or switch the filter to All." (same copy as 3.1).

---

## 15. Theming and design tokens

### 15.1 Token source
Single file `ui/src/theme/tokens.ts`, generated into `tokens.css`. Values are copied from 3.1 `constants.py`.

```ts
export const themes = {
  light: { bg0: "#ffffff", bg1: "#f8f9fa", card: "#ffffff", cardHi: "#e9ecef",
           line: "#dee2e6", text: "#212529", muted: "#6c757d", dim: "#adb5bd",
           up: "#28a745", warn: "#ffc107", err: "#dc3545" },
  dark:  { bg0: "#0d1117", bg1: "#151b26", card: "#1a2130", cardHi: "#232c3f",
           line: "#2c3750", text: "#e6ebf5", muted: "#98a3bb", dim: "#5b6680",
           up: "#2fbf71", warn: "#f2b53d", err: "#ff6b7d" },
};
export const accent = {
  Pinned: "#f0ad4e", "Core Runtime": "#0d6efd", Applications: "#6f42c1",
  Tools: "#d63384", Desktop: "#0dcaf0", Monitoring: "#20c997", "Old Frontends": "#6c757d",
};
```

Rules:
- Components read `var(--bg0)`, `var(--text)`, etc. Never hard-coded colors.
- Glyph chip background is the accent at 15 percent alpha (3.1 used 38/255).
- `theme: system` follows `prefers-color-scheme` and updates live.

### 15.2 Typography
- Title 20 px bold (`lpTitle`), summary 11 px muted, status 12 px, footer 11.5 px muted.
- Font stack: system UI (`-apple-system, Segoe UI, Inter, sans-serif`), monospace for logs and commands (`ui-monospace, SF Mono, Menlo, Consolas`).

### 15.3 Spacing and sizes
- Card: 74 px fixed height, 9×5 px padding, 10 px grid gap, 1–5 columns.
- Rail: 30 px high, 3 px inner padding, 16 px horizontal item padding, 300 ms slide.
- Pin button: 20×20 px.
- Glyph chip: 24×24 px.

---

## 16. Enhancements (every suggested item, placed)

Each item from the earlier review is listed here with the phase it lands in.

### 16.1 Finish what the README promised
| Item | Where | Phase |
|---|---|---|
| Drive core start from `depends_on` | §7.5 | 2 |
| Registry as a data file (`apps.toml`) | §6.1 | 1 |
| Health-history sparklines | §13.3, §8, `latency_ms` | 3 |
| Config profiles (`--profile`, dropdown) | §10, §13.9 | 3 |
| Pluggable service backend trait | §11 | 2 (trait), 4 (systemd), 5 (Windows) |

### 16.2 Reliability and safety
| Item | Where | Phase |
|---|---|---|
| Crash-loop backoff and circuit breaker | §7.4 | 2 |
| Quit behavior setting (leave running vs stop managed) | §16.6 | 2 |
| Per-app lock file, prevent double-start across instances | §16.7 | 2 |
| Atomic config writes with `.bak` | §6.3 | 1 |
| Log rotation detection in tailer (inode) | §9.1 | 1 |
| Re-adopt owned processes after relaunch | §7.1 | 2 |

### 16.3 Observability
| Item | Where | Phase |
|---|---|---|
| Structured events for everything | §9.2, §4.4 | 1 |
| Diagnostics bundle export (redacted) | §12.4, §13.11 | 3 |
| Notifications (crash, circuit open, core ready) | §16.8 | 3 |

### 16.4 Interface
| Item | Where | Phase |
|---|---|---|
| Tray with overall health | §13.11 | 3 |
| Command palette | §13.12 | 3 |
| Keyboard-first navigation and focus rings | §14 | 2 |
| Dependency graph view | §13.13 | 4 |
| Actionable "setup needed" (open or re-pick path, save to overlay) | §16.9 | 2 |
| Responsive layout and reduced motion | §13.15, §5.1 | 2 |

### 16.5 Tauri-specific
| Item | Where | Phase |
|---|---|---|
| Autostart (core stack or none, on login) | §16.10 | 3 |
| Single instance; second launch focuses and forwards args | §16.7 | 2 |
| Auto-update, signed | §19 | 5 |
| Deep links `rama-launchpad://start/platform` | §16.11 | 4 |
| Window state persistence | §17 | 2 |

### 16.6 Quit behavior
Setting `on_quit = "leave_running" | "stop_managed" | "ask"`, default `leave_running` to preserve 3.x. "Ask" shows a dialog listing owned processes.

### 16.7 Single-instance and locks
One Launchpad instance owns `~/.rama_launchpad/launchpad.lock`. A second launch sends its argv to the first and exits. Per-app `<key>.lock` prevents two Launchpads starting the same service.

### 16.8 Notifications
Off by default for routine events, on for crash, circuit open, and core ready. Each is individually toggleable in Settings.

### 16.9 Setup-needed resolution
Card shows `setup needed` with actions: "Locate folder…" (dialog), "Open expected path", "Hide this app" (writes to overlay `hidden`). A chosen path is saved as an overlay `overrides` entry, never by editing the bundled registry.

### 16.10 Autostart
Settings: `autostart = "off" | "core" | "all-pinned"`. Uses the autostart plugin, launches minimized to tray.

### 16.11 Deep links
`rama-launchpad://start/<key>`, `stop/<key>`, `open/<key>`, `core/start`. External stop via deep link is never allowed; it always needs the in-app confirmation.

### 16.12 Plus items from the core review
- Port and lock files: §16.7.
- Structured `--json` everywhere: §10.
- Shell completions: §10 (`completions`).
- `doctor` command: §10, §13.14.
- Docs generated from registry: §18.6.
- Secret redaction: §12.3.
- Validate terminal input in Rust: §9.3.
- Code-sign and notarize: §19.

---

## 17. Persistence and file layout

### 17.1 Data directory

```
~/.rama_launchpad/
  settings.json            typed settings (0600)
  settings.json.bak
  apps.json                user overlay (0600)
  window.json              window size, position, pane widths (tauri-plugin-window-state)
  pinned.json              pinned keys
  owned.json               owned-process records for re-adoption
  launchpad.lock
  profiles/<name>.json     named settings and overlay profiles
  logs/
    <key>.log              (.1 .2 .3 rotated)
    operations.sqlite3     events (WAL)
    operations.sqlite3-wal
  exports/                 status and diagnostics outputs (default location)
```

### 17.2 Migration from 3.x
On first run of the Tauri app, if `~/.rama_launchpad` exists:
- Read `settings.json`, `apps.json`, and `operations.sqlite3` as-is (same keys and schema, versioned).
- Read pinned keys from the PySide `QSettings` store if present (macOS plist `com.…` domain), with a one-time import and a message.
- Never modify or delete 3.x files; the Tauri app writes only its own new fields to `settings.json` and keeps unknown keys intact.

---

## 18. Testing strategy

### 18.1 Port the existing suite first
The 3.1 tests are the behavioral contract. Map each file:

| Python test | Rust/JS target |
|---|---|
| `test_core.py` (specs, deps, probes, procs) | `launchpad-core` unit tests |
| `test_hardening.py` (identity kill, AppleScript quoting, overlay validation) | core integration tests and `redact`/`launch` tests |
| `test_log_store.py` (SQLite store, pruning) | `ops_store` tests |
| `test_window.py` (UI behaviors) | Vitest component tests and Playwright E2E |
| `_helpers.py` | `tests/common` helpers |

### 18.2 Core tests (Rust)
- Registry schema: valid and invalid entries, unknown keys, placeholder expansion, SetupNeeded.
- Overlay merge: hide, override, add, duplicate keys, bad entries reported not fatal.
- Deps: `start_order()` correctness, cycle detection, unknown dependency reporting.
- Matcher: exact token vs regex, shell editor exclusion, `studio.py` does not match `studioXpy`.
- Identity kill: property test that a reused PID with a different start time is never killed.
- Port preflight: holder PID reported.
- Log rotation at boundary (5 MB), keep-3 behavior.
- Settings: atomic write, corrupt file yields a report and `.bak` restore, never silent loss.
- Redaction: keys and patterns, in logs, env, exports.
- Supervisor: backoff timing, circuit open and close, rate-limit window.

### 18.3 Integration tests
- Fake services under `tests/fixtures/`: a tiny HTTP server, a process that exits 1 after 1 s, a process that ignores TERM.
- Full cycle: start, probe Ready, stop with TERM, verify graceful exit; start, ignore TERM, verify KILL after grace; reused-PID simulation.
- Core start sequence with fake daemon and fake model.
- Tailer: write lines, rotate file, verify no lost or duplicated lines.

### 18.4 UI tests
- Vitest: stores, selectors (filter, search, sort, section), card rendering per RunState, rail behavior, keyboard map.
- Playwright against the built app (tauri-driver on Linux CI, WebDriver on macOS where supported): launch, filter, open drawer, confirm external stop dialog, settings change persists.
- Visual regression on the mockup screens in §13 using screenshot baselines for light and dark.

### 18.5 Performance budgets
- Cold start to first paint: under 1.5 s on a current Mac.
- Snapshot tick with 50 apps: under 30 ms of Rust time.
- Idle CPU: under 1 percent with the window open and all apps stopped.
- Memory: under 250 MB RSS with the drawer open and a 5000-line tail.

### 18.6 Docs
Generate the app table in the README from `apps.toml` with a `cargo xtask docs` step, and fail CI if the committed README differs.

---

## 19. CI/CD and release

### 19.1 CI (GitHub Actions)
- Matrix: macOS-latest, ubuntu-latest, windows-latest (Windows runs core tests, macOS-only tests skipped with `cfg`).
- Steps: `cargo fmt --check`, `cargo clippy -D warnings`, `cargo test --workspace`, `pnpm -C ui typecheck`, `pnpm -C ui test`, `pnpm -C ui build`, Playwright smoke on Linux.
- Schema check of `apps.toml` and overlay examples.
- `cargo deny` for licenses and advisories.
- Docs drift check (§18.6).

### 19.2 Release
- `tauri build` per platform. macOS universal binary, codesign and notarize.
- Updater signing key; `latest.json` published with each release.
- Release channel `stable` and `beta`, chosen in Settings.
- Changelog generated from conventional commits.

### 19.3 Versioning
Semantic versioning. Tauri app version and `rama-launchpad` CLI version are the same. Registry `schema_version` increments only on breaking changes, with a migration note.

---

## 20. Phased roadmap

### Phase 0: Foundation (1 week)
- Repo scaffold: Cargo workspace, Tauri 2 app, Vite React TS, CI skeleton.
- Port the 3.1 registry to `apps.toml`, plus schema.
- Token file and theme plumbing (light and dark).
- Decision record: confirm Q1 to Q4 in §22.

### Phase 1: Core port (2 to 3 weeks)
- `registry`, `overlay`, `deps`, `probe`, `process` (launch, stop, identity kill, ownership), `logs`, `settings` (atomic), `ops_store`, `tailer`.
- Port tests from §18.1 and §18.2.
- CLI: `list`, `status`, `start`, `stop` with `--json`.

### Phase 2: Core UI parity (2 to 3 weeks)
- Header, stack strip, nav, toolbar, rail, section and sort, grid and cards, drawer, settings, terminal view.
- Actions menu, confirmation dialog, model picker.
- Single-instance, window state, quit behavior, setup-needed resolution, keyboard map.
- Crash supervisor with backoff and circuit breaker.
- Dark theme and responsive layout.

### Phase 3: Observability and polish (2 weeks)
- Tray, notifications, command palette, sparklines, diagnostics bundle, profiles, autostart.
- Playwright and visual baselines.

### Phase 4: Platform and extras (2 weeks)
- systemd backend, dependency graph view, deep links, `doctor`, completions.
- Launchd hardening and plist path verification.

### Phase 5: Release (1 to 2 weeks)
- Windows backend (process or Task Scheduler), installers, signing, notarization, updater.
- Migration tooling from 3.x and docs.

Rough total: 9 to 12 weeks for one experienced developer. Phases 1 and 2 are the critical path.

---

## 21. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| ps output differs across OSes | Wrong process matches | Abstract in `ProcessTable`; use `sysinfo` as a fallback on Windows |
| Identity via `lstart` is locale-dependent | Kill guard may misjudge | Use `LC_ALL=C` when calling ps; compare start epoch where available |
| Process group semantics differ on Windows | Children not stopped | Job objects on Windows, documented gap until phase 5 |
| Porting drift from Python behavior | Silent regressions | Port tests first; golden tests comparing Python and Rust output on fixtures |
| Overlay compatibility | Users lose config | Same schema, read-compatible; never rewrite unknown keys |
| WebView differences | UI glitches | Test on macOS WKWebView, Windows WebView2, Linux WebKitGTK |
| Launchd plist points to another checkout | Wrong daemon runs | Verify program path against `${ROOT}`; warn (§11) |
| Scope creep from §16 | Delayed parity | Phase gating; §16 items marked by phase |

---

## 22. Open questions

1. **Port vs sidecar:** confirm a full Rust port (recommended, §1) or a temporary Python sidecar for the first release.
2. **Minimum OS:** macOS only at first, or macOS plus Linux from the start?
3. **Registry source:** keep the Rama-specific apps bundled, or let users supply a registry file on day one?
4. **Quit default:** `leave_running` (matches 3.x) or `ask`?
5. **Telemetry:** none (recommended), or opt-in crash reports?
6. **Distribution:** direct download, Homebrew cask, or both?
7. **Brand name:** keep "Rama Launchpad" for the Tauri app, or ship as "Rama Launchpad (Tauri)" during the transition?

---

## Appendix A. Glossary
- **Owned process:** started by Launchpad in this or an earlier session, tracked in `owned.json`.
- **External process:** matches an app's pattern but was not started by Launchpad. Stop needs consent.
- **Core stack:** Daemon, Model, optional Vision, Backend, Web app, started in dependency order.
- **Circuit open:** auto-restart paused after a crash loop.
- **Identity:** the process start time used to confirm a PID still refers to the same process.

## Appendix B. Mapping of 3.1 window regions to Tauri views

| 3.1 region | Tauri/React location |
|---|---|
| Header title and summary | `App.tsx` header |
| Stack strip | `components/StackStrip.tsx` |
| Nav (Apps, Terminal, Settings) | `App.tsx` nav, routes to views |
| Search, rail, section, sort, buttons, Actions | `views/AppsView.tsx` toolbar |
| Card grid and section headers | `views/AppsView.tsx` + `components/Card.tsx` |
| Details drawer | `components/Drawer.tsx` |
| Terminal page | `views/TerminalView.tsx` |
| Settings page | `views/SettingsView.tsx` |
| Footer status line | `App.tsx` footer |
| Toasts | `components/Toast.tsx` |
| Model picker, confirm dialog | `components/Dialog.tsx` |
