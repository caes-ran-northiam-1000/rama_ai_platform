from fastapi.testclient import TestClient

from conftest import register
from rama_server import provider_vault
from rama_server.github_oauth import github_repository_request
from rama_server.routers import github_integration


def test_list_user_repositories_uses_requested_page_and_reports_next(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from rama_server import github_oauth

    captured = {}

    def fake_request(method, url, token=None):
        captured.update(method=method, url=url, token=token)
        return [{"id": 7, "full_name": "team/demo"}], {
            "Link": '<https://api.github.com/user/repos?page=4>; rel="next"',
        }, 200

    monkeypatch.setattr(github_oauth, "_request_json", fake_request)
    rows, has_more = github_oauth.list_user_repositories("github-token", page=3)

    query = parse_qs(urlsplit(captured["url"]).query)
    assert captured["method"] == "GET"
    assert captured["token"] == "github-token"
    assert query["page"] == ["3"]
    assert query["per_page"] == ["100"]
    assert rows == [{"id": 7, "full_name": "team/demo"}]
    assert has_more is True


def test_list_user_repositories_rejects_invalid_page():
    import pytest

    from rama_server.github_oauth import GitHubOAuthError, list_user_repositories

    with pytest.raises(GitHubOAuthError, match="between 1 and 100"):
        list_user_repositories("github-token", page=101)



def test_github_repositories_exposes_pages_and_exact_permission_data(app_factory, monkeypatch):
    with TestClient(app_factory()) as client:
        user = register(client, "github-repository-page")
        calls = []
        monkeypatch.setattr(
            github_integration,
            "_access_token",
            lambda request, user_id: calls.append(user_id) or "github-token",
        )
        monkeypatch.setattr(
            github_integration,
            "list_user_repositories",
            lambda token, page=1: (
                [
                    {
                        "id": 7,
                        "name": "demo",
                        "full_name": "team/demo",
                        "permissions": {
                            "admin": True,
                            "maintain": False,
                            "push": True,
                            "triage": False,
                            "pull": True,
                        },
                    },
                    {
                        "id": 8,
                        "name": "external",
                        "full_name": "other/external",
                        "permissions": None,
                    },
                ],
                page == 2,
            ),
        )

        response = user.req("GET", "/api/integrations/github/repositories?page=2")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["page"] == 2
        assert payload["count"] == 2
        assert payload["has_more"] is True
        assert payload["repositories"][0]["permissions"] == {
            "admin": True, "maintain": False, "push": True, "triage": False, "pull": True,
        }
        assert payload["repositories"][1]["permissions"] is None
        assert calls == [user.data["user_id"]]


def test_github_repositories_rejects_out_of_range_page_before_token_access(app_factory, monkeypatch):
    with TestClient(app_factory()) as client:
        user = register(client, "github-invalid-repository-page")
        monkeypatch.setattr(
            github_integration,
            "_access_token",
            lambda *args: (_ for _ in ()).throw(AssertionError("token must not be requested")),
        )
        for page in (0, 101):
            response = user.req("GET", f"/api/integrations/github/repositories?page={page}")
            assert response.status_code == 422, response.text


def _make_device_flow_ready(client, user_id: str) -> None:
    with client.app.state.platform.connect() as connection:
        connection.execute(
            "UPDATE github_device_flows SET next_poll_at=0 WHERE user_id=?",
            (user_id,),
        )


def test_github_status_requires_session_and_reports_unconfigured(app_factory):
    with TestClient(app_factory()) as client:
        assert client.get("/api/integrations/github/status").status_code == 401
        user = register(client, "github-no-client-id")
        status = user.req("GET", "/api/integrations/github/status")
        assert status.status_code == 200
        assert status.json()["configured"] is False
        assert status.json()["connected"] is False
        missing = user.req("POST", "/api/integrations/github/device/start", json={})
        assert missing.status_code == 503


def test_device_flow_stores_encrypted_tokens_and_never_returns_them(app_factory, monkeypatch):
    app = app_factory(github_client_id="test-oauth-client")
    with TestClient(app) as client:
        user = register(client, "github-connected")
        monkeypatch.setattr(
            github_integration,
            "request_device_code",
            lambda client_id, scope: {
                "device_code": "device-code-secret-value",
                "user_code": "ABCD-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 5,
            },
        )
        monkeypatch.setattr(
            github_integration,
            "poll_device_token",
            lambda client_id, device_code: {
                "access_token": "gho_access-token-secret",
                "refresh_token": "ghr_refresh-token-secret",
                "expires_in": 28800,
                "refresh_token_expires_in": 15897600,
                "scope": "repo,workflow,read:org,offline_access",
                "token_type": "bearer",
            },
        )
        monkeypatch.setattr(
            github_integration,
            "github_user",
            lambda token: {
                "id": 123456,
                "login": "rama-test-user",
                "avatar_url": "https://avatars.githubusercontent.com/u/123456",
                "html_url": "https://github.com/rama-test-user",
            },
        )

        started = user.req("POST", "/api/integrations/github/device/start", json={})
        assert started.status_code == 200, started.text
        device = started.json()
        assert device["user_code"] == "ABCD-1234"
        assert "device_code" not in device
        assert device["verification_uri"] == "https://github.com/login/device"

        # Simulate the elapsed minimum poll interval without sleeping.
        _make_device_flow_ready(client, user.data["user_id"])
        completed = user.req(
            "POST", "/api/integrations/github/device/poll",
            json={"attempt_id": device["attempt_id"]},
        )
        assert completed.status_code == 200, completed.text
        payload = completed.json()
        assert payload["status"] == "connected"
        assert payload["account"]["login"] == "rama-test-user"
        assert "access_token" not in completed.text
        assert "refresh_token" not in completed.text
        assert "gho_access-token-secret" not in completed.text
        assert "ghr_refresh-token-secret" not in completed.text

        connection = client.app.state.platform.get_github_connection(user.data["user_id"])
        assert connection is not None
        assert connection["encrypted_access_token"] != "gho_access-token-secret"
        assert connection["encrypted_refresh_token"] != "ghr_refresh-token-secret"
        assert provider_vault.decrypt_provider_key(
            app.state.settings.secret_key, connection["encrypted_access_token"]
        ) == "gho_access-token-secret"
        assert provider_vault.decrypt_provider_key(
            app.state.settings.secret_key, connection["encrypted_refresh_token"]
        ) == "ghr_refresh-token-secret"
        assert {"repo", "workflow", "read:org", "offline_access"} <= set(connection["scopes"])


def test_device_poll_honors_slow_down_and_pending(app_factory, monkeypatch):
    app = app_factory(github_client_id="test-oauth-client")
    with TestClient(app) as client:
        user = register(client, "github-polling")
        monkeypatch.setattr(
            github_integration,
            "request_device_code",
            lambda client_id, scope: {
                "device_code": "poll-device-code",
                "user_code": "POLL-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 5,
            },
        )
        replies = iter([{"error": "slow_down"}, {"error": "authorization_pending"}])
        monkeypatch.setattr(
            github_integration,
            "poll_device_token",
            lambda client_id, device_code: next(replies),
        )
        started = user.req("POST", "/api/integrations/github/device/start", json={})
        assert started.status_code == 200, started.text
        attempt_id = started.json()["attempt_id"]

        _make_device_flow_ready(client, user.data["user_id"])
        slow = user.req("POST", "/api/integrations/github/device/poll", json={"attempt_id": attempt_id})
        assert slow.status_code == 200, slow.text
        assert slow.json() == {"status": "pending", "poll_after": 10}

        _make_device_flow_ready(client, user.data["user_id"])
        pending = user.req("POST", "/api/integrations/github/device/poll", json={"attempt_id": attempt_id})
        assert pending.status_code == 200, pending.text
        assert pending.json() == {"status": "pending", "poll_after": 10}


def test_device_flow_is_bound_to_the_initiating_rama_user(app_factory, monkeypatch):
    app = app_factory(github_client_id="test-oauth-client")
    with TestClient(app) as client:
        owner = register(client, "github-flow-owner")
        other = register(client, "github-flow-other")
        monkeypatch.setattr(
            github_integration,
            "request_device_code",
            lambda client_id, scope: {
                "device_code": "owner-device-code",
                "user_code": "OWNR-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 5,
            },
        )
        started = owner.req("POST", "/api/integrations/github/device/start", json={})
        assert started.status_code == 200, started.text

        result = other.req(
            "POST", "/api/integrations/github/device/poll",
            json={"attempt_id": started.json()["attempt_id"]},
        )
        assert result.status_code == 404


def test_repository_bridge_rejects_repository_deletion_and_path_traversal():
    for method, path in (
        ("DELETE", "/repos/acme/private-project"),
        ("GET", "/repos/acme/private-project/contents/%2e%2e/secrets"),
        ("GET", "https://attacker.example/repos/acme/private-project"),
        ("GET", "/users/octocat"),
    ):
        try:
            github_repository_request("token-never-used", method, path)
        except Exception as exc:
            assert getattr(exc, "status_code", 400) == 400 or (
                method == "DELETE" and getattr(exc, "status_code", 0) == 403
            )
        else:
            raise AssertionError(f"unsafe GitHub API path was accepted: {method} {path}")
