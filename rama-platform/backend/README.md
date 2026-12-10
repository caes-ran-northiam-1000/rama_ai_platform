# Canonical platform backend

This is the Python source root for the canonical Rama web platform. The
distribution manifest is [`../pyproject.toml`](../pyproject.toml); it installs
the `rama_server` package and the `rama-server` entrypoint.

## Structure

- `rama_server/app.py` assembles the FastAPI application and mounts routers.
- `rama_server/routers/` contains the platform's HTTP route modules.
- `rama_server/llm/`, `rag/`, and `knowledge/` contain model, retrieval, and
  knowledge services.
- `rama_server/sydney/` contains integrated feature-gated workspace, project,
  organization, job, connector, notification, and related services.
- `rama_server/v4/` contains integrated V4 domain services; API exposure is
  flag-gated. It is not the frozen V4 frontend.
- `rama_server/legacy/` contains compatibility/migration code, not the
  preferred location for new features.
- `tests/` at the `rama-platform/` package root verifies the backend.

The root `rama_slm/` package and this backend are separate distributions.
Avoid importing root desktop/UI code into the web server to reuse a feature;
prefer the platform's existing domain/service contracts.

## Run and test

From `rama-platform/`:

```bash
python3.14 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/rama-server serve
.venv/bin/python -m pytest -q
```

Server configuration, data-root selection, feature flags, and deployment
settings are environment-specific. See
[`../deploy/README.md`](../deploy/README.md); do not copy credentials or local
database files into the repository.

---

*Last updated: 2026-11-27*
