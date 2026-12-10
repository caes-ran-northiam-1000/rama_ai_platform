# Rama launchd agents (macOS)


> **Repository classification:** Deployment/service support for the canonical platform; review host-specific paths and secrets. **Scope:** Deployment material for launchd.

These plist files are repo templates. Install paths are host-specific; use
`install_launchd.sh` to render them from the current checkout and Python
environment before loading them. By default the installer renders only the
daemon and backend agents. Set `RAMA_LAUNCHD_INSTALL_EXTRAS=1` to also render
the optional scheduled backup, V4 tick, and corpus watch jobs. Rendering does
not bootstrap or replace already-loaded services.

LaunchAgents are machine-wide per-user names. If multiple Rama checkouts are
used on the same account, the `com.rama.daemon` and `com.rama.backend` labels
must be treated as shared resources: inspect their paths and the active
listeners before bootstrapping. Launchpad starts the active stack directly
from its selected checkout and does not use these labels.

| Label | Schedule | Purpose |
|---|---|---|
| `com.rama.backend` | RunAtLoad + KeepAlive | FastAPI `rama_server` on :8798 (`python3 -m rama_server --root <repo> serve --port 8798`, cwd `rama-platform/backend`) |
| `com.rama.daemon` | RunAtLoad + KeepAlive | `rama_slm.runtime_daemon` on `runtime/rama-runtime.sock` — owns the model for all clients |
| `com.rama.v4ticks` | every 300 s | `scripts/v4_tick_enqueue.py ticks` — drains v4 scheduled jobs |
| `com.rama.backup` | daily 03:30 | `scripts/backup_daily.sh` → `backup_restore.py ... --include-data-room` into `~/Backups/rama/<timestamp>/` |
| `com.rama.corpuswatch` | daily 04:15 | `scripts/corpus_watch_enqueue.py --collection corpus_watch` |

Reload after editing a copy:

```sh
launchctl bootout gui/$(id -u)/com.rama.<name>   # if loaded
cp rama-platform/deploy/launchd/com.rama.<name>.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.rama.<name>.plist
```

`deploy/com.rama.server.plist` (parent dir) is a **deprecated placeholder**
from before the `com.rama.backend` agent existed — do not install it.

---

*Last updated: 2026-11-27*
