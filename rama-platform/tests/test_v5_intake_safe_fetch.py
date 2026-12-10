"""V5 intake safe-fetch tests — Extra Prompt 01 P0 SSRF fix.

``v5/intake/service.py`` URL capture/inspect/browse must route through the
OWIS hardened fetch path (``v5/intake/safe_fetch.py`` →
``v4.owis.fetch``/``safe_url``), never the legacy urllib
``connectors.fetch_url_content`` (check-then-fetch TOCTOU + auto-redirect).

Coverage:

- blocked private/loopback/link-local/metadata IP literals at fetch time
  (registration's ``_assert_public_url`` is patched OFF here on purpose —
  the fetch-time connect validation is the boundary under test, i.e. the
  DNS-rebinding/TOCTOU case the old code could not defend);
- redirect-to-private and redirect-to-non-http(s) rejection on later hops;
- embedded-credential URL rejection;
- oversized body → honest ``partial``/502, never a silent truncation;
- OWIS fetcher unavailable → honest ``failed``/502, NEVER a urllib
  fallback (``connectors.fetch_url_content`` is booby-trapped);
- happy path via a local HTTP server with a patched connect-time resolver
  (``localhost`` → 127.0.0.1 only; every other host still goes through the
  real validator, so IP literals stay blocked).

Patterns reused from ``test_v4_owis_adversarial.py`` (SSRF URL matrix) and
``test_v5_wp13.py`` (settings/app config shape).
"""
from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from rama_server.settings import load_settings
from rama_server.v4.owis.fetch import FetchPolicy
from rama_server.v4.owis.safe_url import UrlPolicy
from rama_server.v5.intake import safe_fetch
from rama_server.v5.intake import service as intake_service

PRINCIPAL = SimpleNamespace(user_id="u1", is_admin=False)


def _settings(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v5": {"source_intake_v1": True},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def svc(tmp_path):
    return intake_service.SourceIntakeService(_settings(tmp_path))


@pytest.fixture
def register_open(monkeypatch):
    """Disable the registration-time ``_assert_public_url`` early check so
    tests exercise FETCH-TIME enforcement (the actual security boundary).
    Without this, obviously-private hosts never reach the fetch path."""
    monkeypatch.setattr(intake_service, "_assert_public_url", lambda url: None)


@pytest.fixture
def local_resolver(monkeypatch):
    """Patch connect-time DNS: only ``localhost`` resolves (to 127.0.0.1);
    every other host goes through the REAL ``resolve_and_validate_ips``,
    so IP literals (127.0.0.1, 169.254.169.254, ::1, …) remain blocked."""
    from rama_server.v4.owis import fetch as owis_fetch
    from rama_server.v4.owis.safe_url import resolve_and_validate_ips

    real = resolve_and_validate_ips

    def fake(host, port, policy=None):
        if host == "localhost":
            return ["127.0.0.1"]
        return real(host, port, policy)

    monkeypatch.setattr(owis_fetch, "resolve_and_validate_ips", fake)


def _policy(*ports: int, max_bytes: int | None = None) -> FetchPolicy:
    """FetchPolicy whose UrlPolicy allows the ephemeral test-server ports
    (plus the OWIS defaults) — everything else about the policy is the
    production hardened default."""
    return FetchPolicy(
        url_policy=UrlPolicy(
            allowed_ports=frozenset({80, 443, 8080, *ports})),
        max_bytes=max_bytes if max_bytes is not None
        else safe_fetch.INTAKE_FETCH_MAX_BYTES,
        timeout_seconds=5.0,
        overall_timeout_seconds=15.0,
    )


def _serve(routes: dict) -> ThreadingHTTPServer:
    """Local HTTP server on 127.0.0.1:0. ``routes`` maps path →
    ``(status, {headers}, body_bytes)``."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - stdlib handler API
            entry = self.server.routes.get(self.path)
            if entry is None:
                status, headers, body = 404, {}, b"not found"
            else:
                status, headers, body = entry
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def log_message(self, *args):  # silence test output
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.routes = routes
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def server():
    srv = _serve({})
    yield srv
    srv.shutdown()
    srv.server_close()


def _register_url(svc, url: str, policy: FetchPolicy | None = None) -> str:
    """Register a url-kind source. ``svc`` must be constructed with the
    fetch policy (see ``make_svc``)."""
    rec = svc.register(kind="url", uri=url, name=None,
                       visibility="private", principal=PRINCIPAL)
    return rec["source_id"]


def _make_svc(tmp_path, policy):
    return intake_service.SourceIntakeService(_settings(tmp_path),
                                              fetch_policy=policy)


# ==========================================================================
# happy path — local HTTP server + patched connect-time resolver
# ==========================================================================

def test_capture_url_happy_path(tmp_path, monkeypatch, register_open,
                                local_resolver, server):
    body = b"Rama V5 intake safe-fetch document.\nSecond paragraph.\n"
    server.routes["/doc.txt"] = (200, {"Content-Type": "text/plain"}, body)
    port = server.server_address[1]
    policy = _policy(port)
    svc = _make_svc(tmp_path, policy)

    # Booby-trap the legacy urllib fetcher: the hardened path must be used.
    def _boom(*a, **k):
        raise AssertionError("legacy urllib fetch_url_content was called")
    monkeypatch.setattr(intake_service.connectors, "fetch_url_content", _boom)

    url = f"http://localhost:{port}/doc.txt"
    sid = _register_url(svc, url)
    out = svc.capture(sid, PRINCIPAL)

    snap = out["snapshot"]
    assert snap["method"] == "http_get"
    assert snap["content_hash"] == hashlib.sha256(body).hexdigest()
    assert snap["bytes"] == len(body)
    meta = snap["meta"]
    assert meta["requested_url"] == url
    assert meta["final_url"] == url
    assert meta["redirect_chain"] == [url]
    assert meta["fetch_status"] == "fetched"
    assert meta["fetch_via"] == "owis.safe_fetch"
    assert meta["status_code"] == 200
    assert meta["mime"] == "text/plain"

    # Snapshot payload on disk is the exact fetched bytes.
    path = svc.settings.data_root / snap["rel_path"]
    assert path.read_bytes() == body

    # Provenance exposes the fetch block for url captures.
    prov = out["provenance"]
    assert prov["fetch"]["fetch_status"] == "fetched"
    assert prov["fetch"]["final_url"] == url

    # Public snapshot listing carries the same meta (contract exposure).
    snaps = svc.snapshots(sid, PRINCIPAL)
    assert snaps[0]["meta"]["requested_url"] == url
    assert snaps[0]["meta"]["redirect_chain"] == [url]


def test_inspect_url_uses_safe_fetch(tmp_path, monkeypatch, register_open,
                                     local_resolver, server):
    body = b"inspect me via hardened fetch\n"
    server.routes["/page.txt"] = (200, {"Content-Type": "text/plain"}, body)
    port = server.server_address[1]
    svc = _make_svc(tmp_path, _policy(port))

    def _boom(*a, **k):
        raise AssertionError("legacy urllib fetch_url_content was called")
    monkeypatch.setattr(intake_service.connectors, "fetch_url_content", _boom)

    sid = _register_url(svc, f"http://localhost:{port}/page.txt")
    out = svc.inspect(sid, PRINCIPAL)
    assert out["status"] == "complete"
    assert "hardened fetch" in out["text"]
    assert out["fetch"]["fetch_status"] == "fetched"
    assert out["fetch"]["requested_url"].endswith("/page.txt")
    # transient: nothing persisted
    assert svc.store.list_snapshots(sid) == []


def test_browse_url_uses_safe_fetch(tmp_path, register_open, local_resolver,
                                    server):
    server.routes["/ok.txt"] = (200, {"Content-Type": "text/plain"}, b"hi")
    port = server.server_address[1]
    svc = _make_svc(tmp_path, _policy(port))
    sid = _register_url(svc, f"http://localhost:{port}/ok.txt")
    out = svc.browse(sid, PRINCIPAL)
    assert out["ok"] is True
    assert out["fetch"]["fetch_status"] == "metadata_only"
    assert out["fetch"]["status_code"] == 200
    assert out["fetch"]["final_url"].endswith("/ok.txt")
    # browse persists nothing
    assert svc.store.list_snapshots(sid) == []


def test_browse_url_http_error_is_not_ok(tmp_path, register_open,
                                         local_resolver, server):
    server.routes["/missing.txt"] = (404, {}, b"")
    port = server.server_address[1]
    svc = _make_svc(tmp_path, _policy(port))
    sid = _register_url(svc, f"http://localhost:{port}/missing.txt")
    out = svc.browse(sid, PRINCIPAL)
    assert out["ok"] is False
    assert out["fetch"]["status_code"] == 404


# ==========================================================================
# blocked destinations — fetch-time enforcement (TOCTOU defence)
# ==========================================================================

BLOCKED_URLS = [
    "http://127.0.0.1/",
    "http://127.0.0.1:8080/admin",
    "http://localhost:9/",          # loopback DNS name, odd port
    "http://[::1]/",                # IPv6 loopback literal
    "http://169.254.169.254/latest/meta-data",   # cloud metadata, link-local
    "http://10.0.0.8/internal",
    "http://192.168.1.1/router",
    "http://100.64.0.1/cgnat",
    "http://0.0.0.0/",
]


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_capture_blocked_ips_422_no_snapshot(tmp_path, register_open, url):
    """Every non-public destination is denied at fetch time → IntakeError
    422 and NO snapshot bytes are persisted."""
    svc = _make_svc(tmp_path, _policy())
    sid = _register_url(svc, url)
    with pytest.raises(intake_service.IntakeError) as ei:
        svc.capture(sid, PRINCIPAL)
    assert ei.value.status_code == 422
    assert svc.store.list_snapshots(sid) == []
    # snapshot dir must not contain stray payload files
    snap_dir = svc.snap_root / sid
    leftovers = list(snap_dir.glob("*")) if snap_dir.exists() else []
    assert leftovers == []


@pytest.mark.parametrize("url", BLOCKED_URLS[:6])
def test_inspect_blocked_ips_422(tmp_path, register_open, url):
    svc = _make_svc(tmp_path, _policy())
    sid = _register_url(svc, url)
    with pytest.raises(intake_service.IntakeError) as ei:
        svc.inspect(sid, PRINCIPAL)
    assert ei.value.status_code == 422


def test_blocked_result_is_honest_at_adapter(tmp_path, register_open):
    """Adapter-level: blocked outcomes carry status='blocked' + chain."""
    dest = tmp_path / "dest"
    res = safe_fetch.fetch_url_to_file("http://169.254.169.254/latest",
                                       dest, policy=_policy())
    assert res.status == "blocked"
    assert res.path is None
    assert "169.254.169.254" in (res.error or "") or "blocked" in (res.error or "")


# ==========================================================================
# redirect attacks — every hop revalidated
# ==========================================================================

def test_redirect_to_private_blocked(tmp_path, register_open, local_resolver,
                                     server):
    port = server.server_address[1]
    target = "http://169.254.169.254/latest/meta-data"
    server.routes["/jump"] = (302, {"Location": target}, b"")
    svc = _make_svc(tmp_path, _policy(port))
    sid = _register_url(svc, f"http://localhost:{port}/jump")
    with pytest.raises(intake_service.IntakeError) as ei:
        svc.capture(sid, PRINCIPAL)
    assert ei.value.status_code == 422
    assert svc.store.list_snapshots(sid) == []

    # Adapter-level: the redirect chain records both hops and the final
    # (blocked) URL is the private target.
    res = safe_fetch.fetch_url_to_file(f"http://localhost:{port}/jump",
                                       tmp_path / "d", policy=_policy(port))
    assert res.status == "blocked"
    assert res.final_url == target
    assert res.redirect_chain == [f"http://localhost:{port}/jump", target]


@pytest.mark.parametrize("location", [
    "file:///etc/passwd",       # scheme downgrade to local file
    "ftp://example.com/x",
    "gopher://example.com/",
])
def test_redirect_to_disallowed_scheme_blocked(tmp_path, register_open,
                                               local_resolver, server,
                                               location):
    port = server.server_address[1]
    server.routes["/downgrade"] = (302, {"Location": location}, b"")
    svc = _make_svc(tmp_path, _policy(port))
    sid = _register_url(svc, f"http://localhost:{port}/downgrade")
    with pytest.raises(intake_service.IntakeError) as ei:
        svc.capture(sid, PRINCIPAL)
    assert ei.value.status_code == 422
    assert svc.store.list_snapshots(sid) == []


def test_redirect_to_loopback_literal_blocked(tmp_path, register_open,
                                              local_resolver, server):
    """Redirect from an allowed host to a loopback IP literal must be
    revalidated and blocked on hop 2."""
    port = server.server_address[1]
    server.routes["/redir"] = (302, {"Location": "http://127.0.0.1:9/x"}, b"")
    svc = _make_svc(tmp_path, _policy(port))
    sid = _register_url(svc, f"http://localhost:{port}/redir")
    with pytest.raises(intake_service.IntakeError) as ei:
        svc.capture(sid, PRINCIPAL)
    assert ei.value.status_code == 422


# ==========================================================================
# credential URLs, oversize, fetcher-unavailable honesty
# ==========================================================================

def test_credential_url_rejected(tmp_path, register_open, local_resolver,
                                 server):
    port = server.server_address[1]
    svc = _make_svc(tmp_path, _policy(port))
    sid = _register_url(svc, f"http://user:pass@localhost:{port}/doc.txt")
    with pytest.raises(intake_service.IntakeError) as ei:
        svc.capture(sid, PRINCIPAL)
    assert ei.value.status_code == 422
    assert "credential" in ei.value.detail.lower() or \
        "blocked" in ei.value.detail.lower()
    assert svc.store.list_snapshots(sid) == []


def test_oversized_body_fails_honestly(tmp_path, register_open, local_resolver,
                                       server):
    big = b"x" * 8192
    server.routes["/big.bin"] = (200, {"Content-Type": "text/plain"}, big)
    port = server.server_address[1]
    svc = _make_svc(tmp_path, _policy(port, max_bytes=1024))
    sid = _register_url(svc, f"http://localhost:{port}/big.bin")
    with pytest.raises(intake_service.IntakeError) as ei:
        svc.capture(sid, PRINCIPAL)
    assert ei.value.status_code == 502
    assert "partial" in ei.value.detail or "exceeds" in ei.value.detail \
        or "byte cap" in ei.value.detail
    assert svc.store.list_snapshots(sid) == []

    # Adapter-level: partial outcome, no payload file retained.
    dest = tmp_path / "dest2"
    res = safe_fetch.fetch_url_to_file(
        f"http://localhost:{port}/big.bin", dest,
        policy=_policy(port, max_bytes=1024))
    assert res.status == "partial"
    assert res.path is None
    assert list(dest.glob("*")) == [] or all(
        p.name.startswith(".") for p in dest.iterdir())


def test_unsupported_mime_is_metadata_only_error(tmp_path, register_open,
                                                 local_resolver, server):
    server.routes["/img.png"] = (200, {"Content-Type": "image/png"}, b"\x89PNG")
    port = server.server_address[1]
    svc = _make_svc(tmp_path, _policy(port))
    sid = _register_url(svc, f"http://localhost:{port}/img.png")
    with pytest.raises(intake_service.IntakeError) as ei:
        svc.capture(sid, PRINCIPAL)
    assert ei.value.status_code == 502
    assert "metadata_only" in ei.value.detail


def test_fetcher_unavailable_never_falls_back_to_urllib(
        tmp_path, register_open, local_resolver, server, monkeypatch):
    """If the OWIS fetcher cannot be imported, intake reports an honest
    failure — it must NOT silently use connectors.fetch_url_content."""
    port = server.server_address[1]
    server.routes["/doc.txt"] = (200, {"Content-Type": "text/plain"}, b"data")
    svc = _make_svc(tmp_path, _policy(port))
    sid = _register_url(svc, f"http://localhost:{port}/doc.txt")

    def _no_owis():
        raise ImportError("httpx missing (simulated)")
    monkeypatch.setattr(safe_fetch, "_owis", _no_owis)

    def _boom(*a, **k):
        raise AssertionError("urllib fallback must never happen")
    monkeypatch.setattr(intake_service.connectors, "fetch_url_content", _boom)

    with pytest.raises(intake_service.IntakeError) as ei:
        svc.capture(sid, PRINCIPAL)
    assert ei.value.status_code == 502
    assert "unavailable" in ei.value.detail or "failed" in ei.value.detail
    assert svc.store.list_snapshots(sid) == []
