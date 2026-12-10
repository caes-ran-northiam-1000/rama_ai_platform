# Rama Platform

`rama-platform/` is the canonical V5 web product and main Rama web experience
in this repository: a FastAPI server and the React single-page application in
`frontend/`. In local development, the V5 UI runs at `http://localhost:5173/`
and uses the backend API at `http://127.0.0.1:8798`. It is a distinct
Python distribution (`rama-platform`, versioned in this directory's
`pyproject.toml`) from the root `rama-slm` desktop/local-model package.

## What is here

| Path | Responsibility | Status |
|---|---|---|
| `backend/rama_server/` | FastAPI app, auth, APIs, domain services, model adapters, RAG, and persistence | Canonical web backend |
| `backend/rama_server/sydney/` | Integrated workspace/project, organization, notification, connector, and durable-job services | Active, feature-gated where configured |
| `backend/rama_server/v4/` and `backend/rama_server/routers/v4*.py` | V4 domain APIs and routers | Integrated, feature-gated server code; not an archived UI |
| `frontend/` | React/Vite web UI consuming the backend APIs | Sole canonical web frontend |
| `deploy/` | Example configuration and deployment/service assets | Operational support; review machine-specific settings before use |
| `tests/` | Platform tests | Tests only |
| `legacy-fixes/` | Historical patch set for an older `webapp/` tree | Reference only; not applied to the canonical frontend |

`../archive/legacy-rama/_old_web_app_v4/` contains the retained V4 design. It
is not the primary UI; Rama Launchpad exposes it under **Old Frontends** as an
open-only link at `http://127.0.0.1:8798/` when the backend is configured to
serve that build. `docs/v4/` is a historical design/evidence archive, while
`backend/rama_server/v4/` is code integrated into this server. These similarly
named paths have different roles.

## Install and run

Python 3.14 is declared by the package manifest. From this directory:

```bash
python3.14 -m venv .venv
.venv/bin/pip install -e '.[dev,gguf]'
.venv/bin/rama-server serve
```

In another terminal:

```bash
cd frontend
npm ci
npm run dev
```

For network or service deployment, use [`deploy/README.md`](deploy/README.md)
and its environment examples. Keep local secrets, credentials, databases, and
user uploads out of Git. Configure the data root and feature flags explicitly
for the environment rather than assuming a developer's local state.

## Feature boundaries

- The backend is authoritative for identities, authorization, project/tenant
  scope, jobs, and durable state. The browser is a client, not a second store.
- Routes and features can be flag-gated. Inspect the active configuration and
  the relevant route/service before treating a design document as a live
  capability.
- V4 APIs remain integrated server modules behind their flags. This does not
  make the old V4 frontend current.
- `frontend/README.md` describes the live UI boundary. The separate
  `rama_data_workbench/`, `rama_coffee_shop/`, and other PySide6 tools are not
  alternate web clients in this package.

## Verification

```bash
.venv/bin/python -m pytest -q
cd frontend
npm run build
npx playwright test
```

Run the smallest relevant suite first. A passing build or focused E2E journey
is evidence for that check only; it is not a full release certificate. See
[`../help_guide/CURRENT_STATE.md`](../help_guide/CURRENT_STATE.md) for accepted
work and outstanding verification, and
[`../help_guide/architecture/FRONTEND_AND_BACKEND_MAP.md`](../help_guide/architecture/FRONTEND_AND_BACKEND_MAP.md)
for the broader repository map.

---

*Last updated: 2026-11-27*
