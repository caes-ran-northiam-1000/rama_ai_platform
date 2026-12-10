# Master Log GUI  ·  v0.3

One window that shows **everything the Rama platform is doing** — backend API traffic,
browser (frontend) events, AI chat and RAG/knowledge calls — as live, filterable streams.
Watch several port pairs at once, replay recordings, and get alerted on error spikes.

```bash
pip install -e .                       # or: pip install PySide6
python -m master_log_gui               # FE http://localhost:5173  ·  BE http://localhost:8798
python -m master_log_gui <fe_url> <be_url> [--theme midnight|daylight] [--accent Indigo|Cyan|Emerald|Amber|Rose] [--layout split|merged|fe|be]
python -m master_log_gui --conn staging=http://h:5173=http://h:8798   # extra port pair (repeatable)
python -m master_log_gui --instance qa --multi                        # own settings group; app survives window close
# or RAMA_FE_URL / RAMA_BE_URL
```

No Rama running? Try it with synthetic data:

```bash
python -m master_log_gui.demo_server   # serves :5173 and :8798 with made-up chat / RAG / auth / ui traffic
python -m master_log_gui
```

PySide6 is the only hard dependency. When `rama_shell_v5` is importable (installed, or the
source tree at `one_wireframe/`), its **theme engine**
(`Prefs` + `UIStyle`) drives this app: all 18 shell themes, colour filters and zoom apply
to every pane, the inspector, insights, dialogs and menus — switch themes live from
*Appearance ▸ Theme* or `Ctrl+K` → *Theme: …*. The accent menu gains *Auto (theme)*,
which follows each theme's own accent. Without rama_shell_v5 the app falls back to its
built-in Midnight/Daylight themes. See *Embedding* to host the widget inside `AppShell`.

## What you get

**Views** — `Split` (Frontend | Backend), `Merged` timeline, or either side alone (Ctrl+1…4).
Each pane has its own live LED, throughput sparkline, issue-rate and p95 latency.

**Spacious, scrollable workspace** — the live workspace, inspector, and each Insights page scroll
vertically when content exceeds the available height; horizontal scrolling is avoided.

**Live and resilient** — SSE tail with automatic reconnect + back-off, 2 s polling fallback, de-duplication
across both URLs, 80 ms batching so bursts never stutter the UI, 20 000-row ring buffer per pane.

**Precise filtering** (global bar + per-pane box + level chips + category menu + one-click presets):

| term | example |
|---|---|
| level | `level:error,warn` |
| category | `cat:knowledge` (RAG) · `cat:chat` · `cat:auth` |
| status | `status:5xx` · `status:>=400` · `status:400..499` |
| latency | `latency:>500` · `latency:>1.5s` · `latency:100..900` |
| age | `age:<5m` · `since:1h` |
| request | `method:POST` · `path:/api/knowledge` · `user:ana` · `via:browser` · `origin:fe` |
| routing | `conn:staging` (named connection) · `trace:abc123` (request correlation id) |
| deep | `deep:/regex\d+/` — regex over the whole row incl. `meta` |
| text | `refund` · `"exact phrase"` · `/regex\d+/` · `meta:top_k` (matched terms highlight in the table) |
| shortcuts | `is:failed` · `is:slow` (≥ 500 ms) · `is:pinned` · `is:ui` |
| negate | `-cat:auth` · `!is:ok` |

**Inspector** — every field, syntax-coloured `meta` JSON, per-stage latency waterfall (when `meta` carries timings),
trace id + *Filter trace*, copy JSON / line / cURL, pin, one-click filter by path, user, category or trace.
**Insights** — Overview (traffic mix, endpoint table, latency histogram), Latency (distribution + slowest endpoints by p95),
Errors (clusters by failure signature), and *Compare…* diffing the last 15m/1h/6h/24h against the previous window.
**Connections** — any number of named FE+BE port pairs in one window; per-connection live state, pause and reconnect;
`conn:name` filters. `--conn`/`--instance`/`--multi` and *Ctrl+K → New window* give you multiple instances.
**Alerts** — *Alert rules…* matches rows against any filter query (min level + cooldown) and raises an OS + in-app notification.
**Replay & record** — record a session to NDJSON, replay `.ndjson/.json/.csv/.log` files at a chosen speed, or drag a
log file onto the window. *Remove replay/file sources* detaches them.
**Everything else** — pin rows (`P`), bookmarks (`Ctrl+B`, jump back to any timestamp), click the throughput sparkline
to scrub the visible window, right-click *Find similar rows* / *Show trace*, saved filter presets (save/manage/delete),
time-window picker (15m…24h/custom), export visible rows as CSV / JSON / NDJSON, server-side CSV export, pause with
buffering, follow/"↓ N new", themes, accents, row density, `Ctrl+K` command palette, mini always-on-top monitor.
Settings persist.

## Shortcuts

`Ctrl+K` palette · `Ctrl+N` new window · `Ctrl+1…4` layout · `Ctrl+F` pane filter · `Ctrl+Shift+F` global filter ·
`Space` pause pane · `Ctrl+Shift+P` pause all · `End` jump to latest · `P` pin · `Ctrl+B` bookmark · `Ctrl+C` copy ·
`Ctrl+L` clear view · `Ctrl+E` export · `Ctrl+R` refresh · `Ctrl+I` details · `Ctrl+J` insights · `F6` next pane

## Behaviour you should know about

- **Panes are scoped by origin.** Rama's Vite dev server proxies `/api` to the backend, so both URLs usually return the
  *same* rows. Frontend shows rows with `via=browser`, Backend shows the rest, Merged shows both. Change a pane's scope
  from its *Origin* menu. Because rows are de-duplicated across feeds, browser events still appear if the Vite URL is down.
- **Clear view** only empties the screen. **Purge my rows on the server** (`⋯` menu) runs `DELETE /api/logs?scope=own`
  *immediately, without a confirmation* — matching the earlier code comment (“no confirmation … per user request”).
  Your old README said there was a confirm dialog; if you want one, wrap `Feed.purge` in a `QMessageBox`.
- Level comes from the status code (≥500 error, ≥400 warning) or, for events without a status, `meta.level`.

## Layout

```
master_log_gui/
  client.py      HTTP + SSE client (pure Python)       query.py    filter language (pure)
  stats.py       percentiles, rates, endpoint table     export.py   CSV/JSON/NDJSON/cURL
  feed.py        connection supervisor (threads → Qt signals)
  model.py · delegate.py   table model + custom row painting
  pane.py        a complete log pane                    inspector.py · insights.py · palette.py
  theme.py · widgets.py    design tokens, LED, sparkline, histogram, waterfall, toast
  connections.py  named FE+BE port pairs + management dialog
  alerts.py       alert rules engine + editor            replay.py    record / replay / file ingest
  app.py         MasterLogWidget / MasterLogWindow / MiniMonitor / main
  demo_server.py synthetic Rama log server
tests/           python -m unittest discover -s tests -t .
```

## Embedding

```python
from master_log_gui.app import MasterLogWidget
page = MasterLogWidget("http://localhost:5173", "http://localhost:8798")   # a plain QWidget
# e.g. in AppShell.build_main_page(): return page   ·   call page.shutdown() on close
```
