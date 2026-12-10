#!/usr/bin/env python3
"""Regenerate ``docs/audit/v4_routes.json`` from the mounted FastAPI app.

DOC-001: the committed route inventory must be generated from the running
application, not maintained by hand. This script builds ``create_app`` with a
throwaway settings root (no model load, no corpus import, no lifespan) and
enumerates every ``/api/v4`` method/path pair.

Usage (from repo root):

    PYTHONPATH=rama-platform/backend \
        /opt/anaconda3/bin/python3 scripts/gen_v4_route_inventory.py

CI runs this and fails when the committed JSON differs
(``git diff --exit-code docs/audit/v4_routes.json``).
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND = REPO / "rama-platform" / "backend"
OUT = REPO / "docs" / "audit" / "v4_routes.json"


def _settings(tmp: Path):
    """Minimal settings mirroring tests/test_v4_routers.py::_settings."""
    from rama_server.settings import load_settings

    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v4": {"v4_core_v1": True},
        "owis": {"owis_v1": True},
    }
    (tmp / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp / "config.json", tmp)


def collect() -> list[dict]:
    """Walk the mounted app and return one ``{path, methods}`` entry per
    ``/api/v4`` method/path combination.

    FastAPI >=0.1xx mounts routers lazily as ``_IncludedRouter`` branches;
    recurse through ``original_router.routes`` and prepend each branch's
    ``include_context.prefix``.
    """
    sys.path.insert(0, str(BACKEND))
    from fastapi.routing import APIRoute
    from rama_server.app import create_app

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        app = create_app(_settings(tmp), load_model=False,
                         import_corpus=False, frontend_dist=tmp / "nodist")
        combos: set[tuple[str, str]] = set()

        def walk(routes, prefix: str) -> None:
            for r in routes:
                if type(r).__name__ == "_IncludedRouter":
                    ctx = getattr(r, "include_context", None)
                    sub_prefix = getattr(ctx, "prefix", "") or ""
                    walk(getattr(r, "original_router").routes,
                         prefix + sub_prefix)
                    continue
                if not isinstance(r, APIRoute):
                    continue
                path = prefix + getattr(r, "path", "")
                if not path.startswith("/api/v4"):
                    continue
                for method in sorted(r.methods or ()):
                    if method in {"HEAD", "OPTIONS"}:
                        continue
                    combos.add((path, method))

        walk(app.routes, "")
        # One entry per (path, method) — matches the historical JSON shape.
        return [{"path": p, "methods": m} for p, m in sorted(combos)]


def main() -> int:
    routes = collect()
    payload = {
        "v4_route_count": len(routes),
        "generated_by": "scripts/gen_v4_route_inventory.py",
        "routes": routes,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"wrote {OUT} ({len(routes)} routes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
