# rama_ai_platform

Local-first AI research and Rama platform workspace. This repository contains the canonical web platform, local model/runtime packages, desktop shells, experiments, data workbenches, scripts, tests, and frozen legacy applications.

## Repository layout

- `rama-platform/` — canonical web product. React/Vite frontend, FastAPI `rama_server` backend, backend tests, and platform docs.
- `rama-engine/` — engine-side Python packages: `rama_slm` runtime/model/corpus stack, `rama_finetuner`, and `rama_coffee_shop` desktop chat.
- `archive/rama-intelligence/` — retained RAG/retrieval clients and sidecars, outside the active web product.
- `rama-artifacts/` — boundary for artifact rendering/generation/exporters (not yet extracted).
- `rama-integrations/` — boundary for external integrations (not yet extracted).
- `rama-data/` — versioned knowledge corpus (`knowledge_bases/knowledge_store`) and the Schema 0 `rama_data_workbench`.
- `infrastructure/` — desktop shell packages (`rama-shell*`) and local tools (`master_log_gui`, `rbsm`, `rama_launchpad`).
- `scripts/` — dataset, training, demo, and backup/restore utilities.
- `tests/` — cross-package pytest suite.
- `docs/` — architecture notes, help guides, decisions, execution reports, and `v5.md` agent conventions.
- `config/` — runtime config (`config/config.json`, `config/config_v*.json`) and admin overlays (`config/main_configs/`).
- `archive/legacy-rama/` — frozen previous applications, experiments, evaluation tools, and platform fix notes.
- `data/`, `runtime/`, `rama_data_room/`, model directories — local runtime state and ignored/generated artifacts.

## Common commands

Backend tests:

```bash
cd rama-platform && python -m pytest tests -q
```

Frontend:

```bash
cd rama-platform/frontend && npm install && npm run dev
cd rama-platform/frontend && npm run typecheck && npm run test
```

Local runtime stack:

```bash
# Runtime daemon (unix socket: runtime/rama-runtime.sock)
PYTHONPATH=rama-engine rama-platform/.venv/bin/python -m rama_slm.runtime_daemon

# Load the configured model into the daemon
PYTHONPATH=rama-engine rama-platform/.venv/bin/python - <<'PY'
from pathlib import Path
from rama_slm import runtime_daemon
print(runtime_daemon.call({"cmd": "load", "config": str(Path("config/config.json").resolve())}, root=Path.cwd(), timeout=600))
PY

# Backend on :8798
rama-platform/.venv/bin/rama-server --root "$(pwd)" serve --port 8798

# Frontend on :5173 (proxies /api to :8798)
cd rama-platform/frontend && VITE_API_PROXY_TARGET=http://127.0.0.1:8798 npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Launchpad GUI (starts/probes the same stack and desktop apps):

```bash
python tools/rama_launchpad/main.py
```

For optional macOS login/scheduled agents, render the daemon and backend
templates for this checkout with
`sh rama-platform/deploy/launchd/install_launchd.sh`. The installer renders
files only; it does not load or restart jobs. Set
`RAMA_LAUNCHD_INSTALL_EXTRAS=1` to also render the backup, V4 tick, and corpus
watch agents. Agent labels are shared across all checkouts for this macOS user,
so inspect the rendered paths and current listeners before bootstrapping them.

Use Launchpad's **Start core stack** action to start the daemon, load the
configured model, and run the backend and frontend together. It uses
`config/config.json` for both model loading and backend settings. Check all
four components from one terminal with
`rama-platform/.venv/bin/python scripts/rama_stack_health.py`. Legacy frontends and older services are
identified separately in Launchpad and are not part of the core stack.

For a standalone start/stop/status window, open [launch_me.app](launch_me.app).
The vector management desktop tool is in [archive/vector-me](archive/vector-me). The Launchpad
entry points at the root-level launcher/tool locations.
The vector tool also supports display-free local commands from its directory:
`python3 __main__.py --status`, `--stale`, or `--activate STORE_NAME`.
Use `--data-root PATH` to select a data root; CLI activation updates the local
active-store marker and does not contact the Rama server.

Run a short live model check with
`rama-platform/.venv/bin/python scripts/rama_stack_smoke.py`. It checks the Vite
frontend and backend readiness, then sends a prompt to the local model. Set
`RAMA_SMOKE_API_KEY` to exercise authenticated backend chat as well.

### Local dev login and acceptance checks

With the backend running on loopback, the webapp sign-in screen's **Dev login**
button issues a local session. The same flow can be exercised with:

```bash
rama-platform/.venv/bin/python scripts/rama_live_acceptance.py
```

This checks the frontend, dev login/session, knowledge retrieval, streamed chat,
and valid citations. It is restricted to a localhost backend because dev login
is only available to loopback clients. To measure retrieval quality against
known targets, run
`rama-platform/.venv/bin/python scripts/rama_retrieval_eval.py docs/retrieval-eval-cases.json`.
See [the knowledge catalog and evaluation cases](docs/knowledge-catalog.md).

### Configuration and recovery

- Runtime/model loading and backend settings use `config/config.json`;
  repository-root relative paths resolve from the checkout root. Admin
  overrides live in `config/main_configs/admin/config.json`.
- If the model is not responding, inspect
  `rama-platform/.venv/bin/python scripts/rama_stack_health.py`, then restart
  the runtime daemon, load the configured model, and start backend/frontend
  with `launch_me.app` or Launchpad's **Start core stack**.
- Backend health's `job_queue` check separates failures in the last 24 hours
  from the timestamp and age of the most recent recorded error. Historical job
  errors alone do not mark the current service unavailable.
- If the frontend proxy fails, confirm the backend is listening on 8798 and
  restart Vite on 5173. If vector retrieval is unavailable, check the active
  vector model and its manifest in `data/vector_store`; the stack health
  command reports the component that failed.

The canonical server no longer imports the full exported corpus while it
starts. Run `rama-platform/.venv/bin/rama-server --root "$PWD" import-corpus`
when you intentionally want to import the paths configured under
`paths.knowledge_store`.

Root CLI (`rama` distribution, after `pip install -e .` or with `PYTHONPATH=rama-engine`):

```bash
PYTHONPATH=rama-engine python main.py status
PYTHONPATH=rama-engine python main.py ask "your question"
```

Config: the active runtime config is `config/config.json`; admin overlays are under `config/main_configs/admin/`. `config.json` at the repository root is kept only as a legacy fallback. Relative paths inside `config/config.json` are repository-root relative.

## Notes

- The Repository Hub feature set, forge setup, security boundaries, release workflow and API surface are documented in [docs/REPOSITORY_HUB.md](docs/REPOSITORY_HUB.md).

- Repository ownership, app boundaries, and the Phase A baseline/recovery workflow are documented in [docs/REPOSITORY_WORKFLOW.md](docs/REPOSITORY_WORKFLOW.md).
- `rama-platform` is the only active web UI/backend. `archive/legacy-rama/` is frozen reference code.
- The rag_88 desktop client is a GUI client for the same `rama_server` backend; it does not ship its own backend.
- `rama-artifacts/` and `rama-integrations/` are boundary directories for future extraction; active artifact/integration code still lives in `rama-platform`.
- Runtime/model/data directories are local state. Do not commit secrets, downloaded models, corpora backups, or generated databases.
- If backend logs show `No module named 'sentence_transformers'`, install the backend embedding extras or switch embedding config to the local GGUF path; core health and daemon model backend can still be OK.
