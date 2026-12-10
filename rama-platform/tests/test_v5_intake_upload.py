"""V5 intake multipart upload — POST /api/v5/intake/sources/upload.

Focused coverage for the upload route added on top of the WP-13 intake
surface (``routers/v5_intake.py``):

- master flag ``v5.source_intake`` off -> 404 and NOTHING written under
  ``data_root/uploads``;
- anonymous caller -> 401 (auth dependency runs before the flag gate);
- valid ``.md`` -> 201, durable ``local_doc`` source, and the serialized
  ``uri`` is redacted to ``local://<filename>`` — no absolute filesystem
  path leaks in the upload response, GET /sources list, or GET /{id};
- empty file -> 400; unsupported extension -> 415; oversized -> 413
  (``server.max_upload_mb`` lowered to 1 MB for the 413 case);
- regression: no ``/Users`` or ``data_root`` absolute path substring in any
  serialized source response.

Conventions reused from ``test_v5_wp13.py`` / ``test_fub01_intake.py``:
``_make_app`` config helper, ``register``/``User.req`` from conftest, flag
keys ``source_intake_v1`` etc. under the ``"v5"`` config section.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings

MASTER_ONLY = {"source_intake_v1": True}
ALL_FLAGS = {"source_intake_v1": True, "intake_capture_v1": True,
             "intake_import_v1": True, "intake_index_v1": True}


def _make_app(tmp_path: Path, v5: dict | None = None, **server):
    """Same shape as test_v5_wp13._make_app; ``**server`` merges into the
    ``server`` config section (e.g. max_upload_mb)."""
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"],
                   **server},
        "v5": v5 or {},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    settings = load_settings(tmp_path / "config.json", tmp_path)
    return create_app(settings, frontend_dist=tmp_path / "nodist"), settings


def _upload(u, filename: str, data: bytes, **params):
    return u.req("POST", "/api/v5/intake/sources/upload",
                 files={"file": (filename, data)}, params=params)


def _uploads_dir(settings) -> Path:
    return settings.data_root / "uploads"


def _assert_no_abs_path(payload, tmp_path: Path, settings) -> None:
    """No serialized source response may contain an absolute fs path."""
    blob = json.dumps(payload)
    assert str(tmp_path) not in blob
    assert str(settings.data_root) not in blob
    assert "/Users/" not in blob
    assert "data_root" not in blob


# ------------------------------------------------------------- flag gating --

def test_upload_master_flag_off_404_and_no_file(tmp_path):
    """Flag off -> 404 BEFORE any file is written under data_root/uploads."""
    app, settings = _make_app(tmp_path, {})
    with TestClient(app) as c:
        u = register(c, "upload-noflag")
        r = _upload(u, "notes.md", b"# hello\n")
        assert r.status_code == 404, r.text
        updir = _uploads_dir(settings)
        assert not updir.exists() or not any(updir.iterdir())


def test_upload_unauthenticated_401(tmp_path):
    """Anonymous POST -> 401; auth dependency runs before flag check."""
    app, _ = _make_app(tmp_path, ALL_FLAGS)
    with TestClient(app) as c:
        r = c.post("/api/v5/intake/sources/upload",
                   files={"file": ("notes.md", b"# hello\n")})
        assert r.status_code == 401, r.text


# ------------------------------------------------------------- happy path --

def test_upload_md_201_redacted_uri(tmp_path):
    """Valid .md upload -> 201 local_doc source; uri is local://<name>,
    never an absolute path — verified on upload response, list, and detail."""
    app, settings = _make_app(tmp_path, MASTER_ONLY)
    with TestClient(app) as c:
        u = register(c, "upload-md")
        r = _upload(u, "field-notes.md", b"# Monsoon log\n\nCloud base 900m.\n")
        assert r.status_code == 201, r.text
        body = r.json()
        src = body["source"]
        assert src["kind"] == "local_doc"
        assert src["name"] == "field-notes.md"
        assert src["status"] == "proposed"
        assert src["uri"].startswith("local://")
        assert "/" not in src["uri"][len("local://"):]
        _assert_no_abs_path(body, tmp_path, settings)

        # durable file exists under data_root/uploads
        updir = _uploads_dir(settings)
        assert updir.is_dir()
        written = list(updir.iterdir())
        assert len(written) == 1 and written[0].suffix == ".md"
        assert written[0].read_bytes() == b"# Monsoon log\n\nCloud base 900m.\n"

        # GET /sources list — redacted too
        r = u.req("GET", "/api/v5/intake/sources")
        assert r.status_code == 200, r.text
        sources = r.json()["sources"]
        assert [s["source_id"] for s in sources] == [src["source_id"]]
        listed = sources[0]
        assert listed["uri"].startswith("local://")
        _assert_no_abs_path(r.json(), tmp_path, settings)

        # GET /sources/{id} detail — redacted too
        r = u.req("GET", f"/api/v5/intake/sources/{src['source_id']}")
        assert r.status_code == 200, r.text
        detail = r.json()
        assert detail["uri"].startswith("local://")
        _assert_no_abs_path(detail, tmp_path, settings)


def test_upload_filename_path_traversal_sanitized(tmp_path):
    """A hostile filename cannot escape data_root/uploads: only the basename
    is kept (Path(...).name) and the stored name is client-safe."""
    app, settings = _make_app(tmp_path, MASTER_ONLY)
    with TestClient(app) as c:
        u = register(c, "upload-traversal")
        r = _upload(u, "../../etc/evil.md", b"# pwn\n")
        assert r.status_code == 201, r.text
        src = r.json()["source"]
        # basename only — no traversal segments anywhere in the record
        assert ".." not in src["name"] and "/" not in src["name"]
        _assert_no_abs_path(r.json(), tmp_path, settings)
        # file landed inside uploads dir, not /etc
        updir = _uploads_dir(settings)
        assert all(p.parent == updir for p in updir.iterdir())


# ------------------------------------------------------------- rejections ---

def test_upload_empty_file_400(tmp_path):
    app, settings = _make_app(tmp_path, MASTER_ONLY)
    with TestClient(app) as c:
        u = register(c, "upload-empty")
        r = _upload(u, "empty.md", b"")
        assert r.status_code == 400, r.text
        # temp file cleaned up — nothing durable under uploads
        updir = _uploads_dir(settings)
        assert not updir.exists() or not any(updir.iterdir())


def test_upload_unsupported_extension_415(tmp_path):
    app, settings = _make_app(tmp_path, MASTER_ONLY)
    with TestClient(app) as c:
        u = register(c, "upload-ext")
        r = _upload(u, "payload.exe", b"MZ\x90\x00")
        assert r.status_code == 415, r.text
        updir = _uploads_dir(settings)
        assert not updir.exists() or not any(updir.iterdir())


def test_upload_oversized_413(tmp_path):
    """server.max_upload_mb=1 -> a ~1.5 MB .md upload trips the route's
    streaming limit (413) while staying under the middleware body cap
    (max_upload_mb + 1 MB slack in app.py)."""
    app, settings = _make_app(tmp_path, MASTER_ONLY, max_upload_mb=1)
    assert settings.max_upload_mb == 1
    with TestClient(app) as c:
        u = register(c, "upload-big")
        big = b"x" * (1024 * 1024 + 512 * 1024)  # 1.5 MB > 1 MB limit
        r = _upload(u, "big.md", big)
        assert r.status_code == 413, r.text
        # partial temp file removed
        updir = _uploads_dir(settings)
        assert not updir.exists() or not any(updir.iterdir())


# --- Prompt-08 final patch: visibility enforcement + snapshot redaction ---

def test_visibility_workspace_shared_rejected(tmp_path):
    """Backend enforces private-only: register + upload reject
    workspace/shared and persist nothing."""
    app, settings = _make_app(tmp_path, ALL_FLAGS)
    with TestClient(app) as c:
        u = register(c, "vis-check")
        for vis in ("workspace", "shared"):
            r = u.req("POST", "/api/v5/intake/sources",
                      json={"kind": "url", "uri": "https://example.com/x",
                            "visibility": vis})
            assert r.status_code == 422, (vis, r.text)
            r = _upload(u, "a.md", b"# hi", visibility=vis)
            assert r.status_code == 422, (vis, r.text)
        r = u.req("GET", "/api/v5/intake/sources")
        assert r.json()["sources"] == []
        assert not _uploads_dir(settings).exists() or \
            not list(_uploads_dir(settings).iterdir())


def test_capture_and_snapshots_no_path_leak(tmp_path):
    """capture provenance.origin + snapshot meta.source_path + snapshot
    list must not leak absolute paths."""
    app, settings = _make_app(tmp_path, ALL_FLAGS)
    with TestClient(app) as c:
        u = register(c, "leak-check")
        # local_doc confinement: fixture must live inside data_root
        fx = settings.data_root / "doc.md"
        fx.parent.mkdir(parents=True, exist_ok=True)
        fx.write_text("# leak check\n\nunique phrase")
        r = u.req("POST", "/api/v5/intake/sources",
                  json={"kind": "local_doc", "uri": str(fx), "name": "doc.md"})
        assert r.status_code == 201, r.text
        sid = r.json()["source_id"]
        cap = u.req("POST", f"/api/v5/intake/sources/{sid}/capture", json={})
        assert cap.status_code == 200, cap.text
        _assert_no_abs_path(cap.json(), tmp_path, settings)
        snaps = u.req("GET", f"/api/v5/intake/sources/{sid}/snapshots")
        assert snaps.status_code == 200
        _assert_no_abs_path(snaps.json(), tmp_path, settings)
        lst = u.req("GET", "/api/v5/intake/sources")
        _assert_no_abs_path(lst.json(), tmp_path, settings)


def test_legacy_shared_record_not_cross_user_readable(tmp_path):
    """Private-only contract: a persisted shared record is NOT readable
    or listable by another user; owner still sees it."""
    app, settings = _make_app(tmp_path, ALL_FLAGS)
    with TestClient(app) as c:
        owner = register(c, "owner")
        other = register(c, "other")
        r = owner.req("POST", "/api/v5/intake/sources",
                      json={"kind": "url", "uri": "https://example.com/o"})
        assert r.status_code == 201
        sid = r.json()["source_id"]
        # simulate a legacy shared record directly in the store
        store = app.state.settings.data_root
        from rama_server.v5.intake.store import IntakeStore
        st = IntakeStore(store)
        with st._connect() as conn:  # noqa: SLF001
            conn.execute(
                "UPDATE v5_intake_sources SET visibility=? WHERE source_id=?",
                ("shared", sid))
        # other user: detail 404, absent from list
        assert other.req("GET", f"/api/v5/intake/sources/{sid}").status_code == 404
        lst = other.req("GET", "/api/v5/intake/sources").json()["sources"]
        assert all(s["source_id"] != sid for s in lst)
        # owner still reads it
        assert owner.req("GET", f"/api/v5/intake/sources/{sid}").status_code == 200


def test_openapi_visibility_pattern_private_only(tmp_path):
    app, _ = _make_app(tmp_path, ALL_FLAGS)
    with TestClient(app) as c:
        spec = c.get("/openapi.json")
        if spec.status_code != 200:
            pytest.skip("openapi not exposed")
        body = spec.json()
        # find RegisterBody schema
        schemas = body.get("components", {}).get("schemas", {})
        rb = schemas.get("RegisterBody", {})
        vis = rb.get("properties", {}).get("visibility", {})
        assert vis.get("pattern") == "^private$"
