"""Security header + transport-hardening coverage for the platform app.

Covers the v3 briefing requirements: nosniff, Referrer-Policy, CSP /
frame-ancestors, Permissions-Policy, HSTS only under TLS, explicit CORS
origins (never ``*``), and Host-header validation.
"""
from __future__ import annotations

from fastapi.testclient import TestClient


def _assert_baseline_headers(r) -> None:
    h = r.headers
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer"
    assert "camera=()" in h["permissions-policy"]
    assert h["cross-origin-opener-policy"] == "same-origin"
    csp = h["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    assert "form-action 'self'" in csp


def test_api_health_security_headers(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    _assert_baseline_headers(r)
    assert r.headers["cache-control"] == "no-store"


def test_hsts_absent_on_plain_http(client):
    # loopback/dev HTTP must NOT send HSTS (browsers would pin the host to TLS)
    assert "strict-transport-security" not in client.get("/api/health").headers


def test_spa_route_gets_security_headers(app_factory, tmp_path):
    dist = tmp_path / "nodist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>spa</body></html>", encoding="utf-8")
    with TestClient(app_factory()) as c:
        r = c.get("/chat/some/deep/link")
        assert r.status_code == 200
        assert "spa" in r.text
        _assert_baseline_headers(r)
        # SPA fallback is not an API route: no-store does not apply, index is no-cache
        assert r.headers["cache-control"] == "no-cache"
        # static assets still pass through the same middleware
        (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
        r2 = c.get("/favicon.svg")
        _assert_baseline_headers(r2)


def test_no_cors_headers_by_default(client):
    # cors_origins defaults to [] -> CORSMiddleware is not mounted at all
    r = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_explicit_origin_never_wildcard(app_factory):
    with TestClient(app_factory(cors_origins=["https://app.example.com"])) as c:
        r = c.get("/api/health", headers={"Origin": "https://app.example.com"})
        assert r.headers["access-control-allow-origin"] == "https://app.example.com"
        # an unlisted origin gets no ACAO
        r2 = c.get("/api/health", headers={"Origin": "https://other.example.com"})
        assert "access-control-allow-origin" not in r2.headers
        # preflight also echoes only the explicit origin
        pre = c.options("/api/health", headers={
            "Origin": "https://app.example.com",
            "Access-Control-Request-Method": "GET"})
        assert pre.headers["access-control-allow-origin"] == "https://app.example.com"


def test_untrusted_host_rejected(client):
    # TrustedHostMiddleware is active whenever allowed_hosts != ["*"]
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
