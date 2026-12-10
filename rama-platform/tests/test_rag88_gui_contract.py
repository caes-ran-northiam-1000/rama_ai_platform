"""Contract test: every /api/* path the rag_88 GUI calls must resolve on the
single rama_server backend (canonical routers + mounted rag_master routes).

Guards against the failure mode where the client ships calls to endpoints the
backend does not serve. Path parameters are normalized so {cid} matches
{collection_id}; a GUI literal also passes when it is a strict prefix of a
server route (e.g. startswith("/api/admin") checks).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

RAG88_MAIN = Path(__file__).resolve().parents[2] / "archive" / "rama-intelligence" / "rag_88" / "main.py"

_PARAM = re.compile(r"\{[^}/]+\}")
_LITERAL = re.compile(r"""[furb]*["'](/api/[^"'\s]+)["']""")


def _norm(path: str) -> str:
    return _PARAM.sub("{}", path)


def _gui_paths() -> set[str]:
    src = RAG88_MAIN.read_text(encoding="utf-8")
    paths = {_norm(m.group(1)) for m in _LITERAL.finditer(src)}
    # Drop pure prefix checks that are not themselves routes but are covered
    # by the prefix rule below anyway; keep everything — prefix rule handles it.
    return {p for p in paths if p.count("/") >= 2}


def _server_paths(app) -> set[str]:
    # app.routes holds lazy _IncludedRouter entries; the OpenAPI schema is the
    # materialized route table (paths only — method checking is out of scope).
    return {_norm(p) for p in app.openapi().get("paths", {})}


@pytest.fixture(scope="module")
def server_app(tmp_path_factory):
    pytest.importorskip("rama_server.app")
    from rama_server.app import create_app
    from rama_server.settings import load_settings

    root = tmp_path_factory.mktemp("contract")
    cfg = {
        "paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
    }
    (root / "config.json").write_text(json.dumps(cfg))
    return create_app(load_settings(root / "config.json", root), frontend_dist=root / "nodist")


def _segments(path: str) -> list[str]:
    return [s for s in path.split("/") if s]


def _shape_match(gui_path: str, server_path: str) -> bool:
    """A GUI literal is served when a server route has the same shape: equal
    segment count and each segment equal, or either side is a path parameter
    (normalized ``{}``). Client params may resolve to literal server segments —
    e.g. ``/sources/{sid}/{action}`` is satisfied by ``/sources/{id}/browse``."""
    g, s = _segments(gui_path), _segments(server_path)
    if len(g) != len(s):
        return False
    return all(a == b or a == "{}" or b == "{}" for a, b in zip(g, s))


def test_rag88_gui_endpoints_exist_on_backend(server_app):
    if not RAG88_MAIN.is_file():
        pytest.skip("rag_88 checkout not present")
    gui = _gui_paths()
    server = sorted(_server_paths(server_app))
    missing = []
    for path in sorted(gui):
        if any(_shape_match(path, route) for route in server):
            continue
        # Prefix usage: client may only startswith() the path (e.g. "/api/admin").
        if any(route == path or route.startswith(path + "/") for route in server):
            continue
        missing.append(path)
    assert not missing, "rag_88 GUI calls endpoints the backend does not serve:\n" + "\n".join(missing)
