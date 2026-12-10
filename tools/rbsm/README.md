# RBSM — Rama Backend Stats & Manager

Unified admin console for the Rama backend, built on `rama_shell_v5` (PySide6).
One window, every monitor function: overview stats, live requests + trace
waterfall, sessions, API keys, activity, cost/token accounting, quality/eval
signals, alerting rules, daemon control, deploy state and audit trail.

## Run

```bash
# from tools/rbsm (or after `pip install -e .`)
python -m rbsm                      # uses RBSM_BASE or http://127.0.0.1:8798
python -m rbsm http://host:8798     # explicit backend URL
RBSM_BASE=http://host:8798 python -m rbsm
RBSM_ADMIN_KEY=... python -m rbsm   # optional admin-key header auth
```

Launched from `rama_launchpad` as the "RBSM" tile.

## Tabs

| Tab | What it shows |
|---|---|
| Overview | version, uptime, model state, queue, 24h request/token metrics |
| Requests | live request feed (filterable) + per-request span waterfall; cancel active generations |
| Sessions | active logins; kick = revoke sessions + keys |
| Keys | active API keys; revoke selected |
| Activity | audit/activity feed |
| Cost | token accounting priced via `rates.json` (per-model, prompt/completion split) |
| Quality | thumbs-down clustering from `/api/admin/feedback` |
| Alerts | local rule engine (error rate, queue, slow gen, model down, spikes) + optional webhook |
| Daemon | start/stop/load/unload the runtime daemon over `runtime/rama-runtime.sock`; test generate |
| Deploy | live build/runtime state |
| Audit | immutable admin audit trail |
| Settings | poll interval, alert webhook, connection test |

Only the visible tab polls; timers pause when the window loses focus and each
page has a manual pause button.

## Cost rates

`rates.json` (bundled with the package) maps USD per 1M tokens:

```json
{
  "default_per_1m": 0.30,
  "by_model": {
    "lfm2.5": {"per_1m": 0.10, "prompt_per_1m": 0.08, "completion_per_1m": 0.20},
    "nomic-embed": 0.02
  }
}
```

A model entry can be a flat number or an object with optional
`prompt_per_1m`/`completion_per_1m` overrides.

## Tests

```bash
python -m unittest discover -s tests -v
```
