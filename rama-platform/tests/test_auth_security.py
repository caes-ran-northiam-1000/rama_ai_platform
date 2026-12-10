from fastapi.testclient import TestClient

from conftest import PASSWORD, register


def test_first_user_is_admin_and_verified(client):
    admin = register(client, "alice")
    assert admin.data["is_admin"] is True
    assert not admin.data.get("verification_required")
    bob = register(client, "bob")
    assert bob.data["is_admin"] is False
    assert not bob.data.get("verification_required")  # no stuck accounts without an email provider


def test_csrf_required_for_session_mutations(client):
    u = register(client, "alice")
    client.cookies.set("rama_session", u.cookie)
    r = client.patch("/api/account/preferences", json={"memory_enabled": True})
    assert r.status_code == 403
    r = u.req("PATCH", "/api/account/preferences", json={"memory_enabled": True})
    assert r.status_code == 200, r.text


def test_login_logout_and_bad_password(client):
    register(client, "alice")
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"username": "alice", "password": "nope-nope-nope"}).status_code == 401
    r = client.post("/api/auth/login", json={"username": "alice", "password": PASSWORD})
    assert r.status_code == 200
    assert client.get("/api/auth/me").json()["user"]["username"] == "alice"
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.get("/api/auth/me").json()["user"] is None


def test_login_rate_limited_per_ip(app_factory):
    with TestClient(app_factory(login_rate_per_minute=3)) as c:
        codes = [c.post("/api/auth/login", json={"username": "x", "password": "y"}).status_code for _ in range(5)]
    assert 429 in codes


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"


def test_hsts_and_secure_cookie_when_https(app_factory):
    with TestClient(app_factory(public_url="https://rama.example.com"), base_url="https://rama.example.com") as c:
        assert "strict-transport-security" in c.get("/api/health").headers
        r = c.post("/api/auth/register", json={"first_name": "A", "last_name": "B", "username": "alice", "email": "a@example.com",
                                               "password": PASSWORD, "confirm_password": PASSWORD})
        assert r.status_code == 200
        assert "secure" in r.headers["set-cookie"].lower()
        assert "httponly" in r.headers["set-cookie"].lower()


def test_untrusted_host_header_rejected(client):
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


def test_spoofed_forwarded_for_ignored_without_trusted_proxy(app_factory):
    with TestClient(app_factory(login_rate_per_minute=2)) as c:
        codes = [c.post("/api/auth/login", json={"username": "x", "password": "y"},
                        headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(4)]
    assert 429 in codes


def test_body_size_limit(app_factory):
    with TestClient(app_factory(max_body_mb=1)) as c:
        r = c.post("/api/auth/login", content=b"x" * (2 * 1024 * 1024), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_password_change_requires_current_and_revokes_keys(client):
    u = register(client, "alice")
    key = u.req("POST", "/api/account/api-keys", json={"name": "k", "scopes": ["chat"]}).json()["key"]
    bad = u.req("POST", "/api/account/password", json={"current_password": "wrong-wrong",
                                                      "password": "New-Password-77-x", "confirm_password": "New-Password-77-x"})
    assert bad.status_code == 400
    ok = u.req("POST", "/api/account/password", json={"current_password": PASSWORD,
                                                     "password": "New-Password-77-x", "confirm_password": "New-Password-77-x"})
    assert ok.status_code == 200, ok.text
    client.cookies.clear()
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {key}"}).status_code == 401
