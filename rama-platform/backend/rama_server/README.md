# `rama_server`

`rama_server` is the FastAPI application package used by the canonical
`rama-platform` web product. The package is installed from
`rama-platform/pyproject.toml`; its application assembly and command entrypoint
are in `app.py` and `__main__.py`.

## Runtime areas

- `routers/` mounts HTTP APIs; `sydney/routers/` and `v4*.py` expose
  feature-gated domain routes.
- `knowledge/`, `rag/`, and `llm/` provide knowledge ingestion, retrieval,
  and model-provider boundaries.
- `sydney/` provides integrated workspace/projects, organizations, jobs,
  notifications, connectors, and other platform services.
- `v4/` contains integrated feature-gated V4 service modules. These are
  server code, unlike `_old_web_app_v4/`, the frozen frontend.
- `legacy/` is compatibility/migration support. Check call sites before
  extending it.
- `settings.py`, `config.py`, and `integration.py` define configuration and
  feature integration; source defaults can be overridden by deployment
  configuration.

The server owns authorization and durable state. Frontend and desktop clients
must use its API contracts rather than opening another copy of server-owned
databases as their production persistence layer.

---

*Last updated: 2026-11-27*
