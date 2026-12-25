from __future__ import annotations

import hashlib
import sqlite3
import subprocess
from pathlib import Path

import pytest

from rama_server.repository_hub import (
    ForgeConnectionStore, RepositoryHubError, copilot_context, git_overview,
    merge_preview, quality_report, regression_plan, forge_pull_request_detail,
    submit_forge_pull_request_review, list_forge_pull_requests,
    verify_forge_connection, list_forge_pipelines,
)


def test_forge_headers_apply_provider_auth_schemes_and_validate_tokens():
    from rama_server.repository_hub import _forge_headers

    token = "a-valid-test-token"
    assert _forge_headers("gitlab", token)["PRIVATE-TOKEN"] == token
    assert _forge_headers("bitbucket", token)["Authorization"] == "Bearer " + token
    assert _forge_headers("gitea", token)["Authorization"] == "token " + token
    assert _forge_headers("forgejo", token)["Authorization"] == "token " + token


@pytest.mark.parametrize(
    "token",
    [
        "too-short",
        "a" * 8193,
        "valid-token-with-newline\n",
        "valid-token-with-carriage-return\r",
        "valid-token-with-tab\t",
        "valid-token-with-unit-separator\x1f",
        "valid-token-with-del\x7f",
        "valid-token-with-c1-control\x85",
    ],
)
def test_forge_headers_reject_invalid_legacy_or_corrupted_tokens(token):
    from rama_server.repository_hub import _forge_headers

    with pytest.raises(RepositoryHubError, match="invalid control characters|empty, too long"):
        _forge_headers("gitea", token)


def test_forge_headers_reject_unknown_provider():
    from rama_server.repository_hub import _forge_headers

    with pytest.raises(RepositoryHubError, match="Unsupported forge provider"):
        _forge_headers("unknown", "a-valid-test-token")


@pytest.mark.parametrize(
    ("provider", "response", "expected_path", "expected_query", "has_more"),
    [
        (
            "gitlab", [{"id": 7, "path_with_namespace": "group/demo", "name": "demo"}],
            "/projects", {"membership": "true", "per_page": 30, "page": 2,
                          "order_by": "last_activity_at"}, False,
        ),
        (
            "bitbucket", {"values": [{"uuid": "{repo-id}", "full_name": "team/demo"}],
                          "next": "https://api.bitbucket.org/2.0/repositories?pagelen=30&page=3"},
            "/repositories", {"role": "member", "pagelen": 30, "page": 2}, True,
        ),
        (
            "gitea", [{"id": 9, "full_name": "team/demo"}],
            "/user/repos", {"limit": 30, "page": 2, "sort": "updated"}, False,
        ),
        (
            "forgejo", [{"id": 11, "full_name": "team/demo"}],
            "/user/repos", {"limit": 30, "page": 2, "sort": "updated"}, False,
        ),
    ],
)
def test_forge_repository_listing_uses_native_page_controls(
    monkeypatch, provider, response, expected_path, expected_query, has_more,
):
    import rama_server.repository_hub as hub

    calls = []
    monkeypatch.setattr(
        hub, "forge_get",
        lambda connection, selected_provider, path, query=None:
            calls.append((selected_provider, path, query)) or response,
    )

    items, actual_has_more = hub.list_forge_repositories(
        {"token": "forge-token", "base_url": "https://forge.example/api"},
        provider, page=2,
    )

    assert items[0]["full_name"] in {"group/demo", "team/demo"}
    assert actual_has_more is has_more
    assert calls == [(provider, expected_path, expected_query)]


def test_forge_repository_listing_rejects_out_of_range_page():
    import rama_server.repository_hub as hub

    with pytest.raises(RepositoryHubError, match="between 1 and 100"):
        hub.list_forge_repositories(
            {"token": "forge-token", "base_url": "https://forge.example/api"},
            "gitea", page=101,
        )


def test_forge_credentials_are_encrypted_and_user_scoped(tmp_path):
    db = tmp_path / "forges.sqlite3"
    store = ForgeConnectionStore(db, "test-secret", allowed_hosts=["git.example.test"])
    result = store.save("alice", "gitea", "gitea-token-that-is-not-short", "https://git.example.test")
    assert result["connected"] is True
    assert store.get("alice", "gitea")["token"] == "gitea-token-that-is-not-short"
    assert store.get("bob", "gitea") is None
    with sqlite3.connect(db) as conn:
        value = conn.execute("SELECT encrypted_token FROM forge_connections").fetchone()[0]
    assert "gitea-token-that-is-not-short" not in value


@pytest.mark.parametrize(
    ("provider", "profile", "expected_account"),
    [
        ("gitlab", {"username": "alice", "name": "Alice"}, "alice"),
        ("bitbucket", {"nickname": "alice-cloud", "display_name": "Alice"}, "alice-cloud"),
        ("gitea", {"login": "alice-gitea", "full_name": "Alice"}, "alice-gitea"),
        ("forgejo", {"login": "alice-forgejo", "full_name": "Alice"}, "alice-forgejo"),
    ],
)
def test_forge_connection_verifies_authenticated_user_profile(
    monkeypatch, provider, profile, expected_account,
):
    import rama_server.repository_hub as hub

    calls = []
    def fake_get(connection, selected_provider, path, query=None):
        calls.append((connection, selected_provider, path))
        return profile
    monkeypatch.setattr(hub, "forge_get", fake_get)

    result = verify_forge_connection(
        {"base_url": "https://git.example/api", "token": "secret-token-value"},
        provider,
    )

    assert result == {"account": expected_account}
    assert calls[0][1:] == (provider, "/user")
    assert calls[0][0]["token"] == "secret-token-value"


@pytest.mark.parametrize("profile", [None, [], {}, {"username": {"unexpected": "object"}}])
def test_forge_connection_rejects_unrecognized_user_profile(monkeypatch, profile):
    import rama_server.repository_hub as hub

    monkeypatch.setattr(hub, "forge_get", lambda *args, **kwargs: profile)
    with pytest.raises(RepositoryHubError, match="authenticated"):
        verify_forge_connection(
            {"base_url": "https://git.example/api", "token": "secret-token-value"},
            "gitea",
        )


def test_connect_forge_does_not_store_an_unverified_replacement_token(monkeypatch):
    from fastapi import HTTPException
    from types import SimpleNamespace
    from rama_server.routers import repository_hub as routes

    class FakeStore:
        saved = False

        def validate_base_url(self, provider, base_url):
            return "https://git.example/api/v1"

        def save(self, *args):
            self.saved = True
            raise AssertionError("invalid credentials must not be persisted")

    store = FakeStore()
    monkeypatch.setattr(routes, "_forge_store", lambda request: store)
    def reject_candidate(connection, provider):
        raise RepositoryHubError("Forge rejected the token or its permissions.")
    monkeypatch.setattr(routes, "verify_forge_connection", reject_candidate)

    with pytest.raises(HTTPException) as exc:
        routes.connect_forge(
            "gitea",
            routes.ForgeConnectionIn(token="replacement-token-value"),
            None,
            SimpleNamespace(user_id="alice"),
        )

    assert exc.value.status_code == 400
    assert store.saved is False


def test_connect_forge_saves_only_after_identity_validation(monkeypatch):
    from types import SimpleNamespace
    from rama_server.routers import repository_hub as routes

    class FakeStore:
        saved = False

        def validate_base_url(self, provider, base_url):
            return "https://git.example/api/v1"

        def save(self, user_id, provider, token, base_url):
            self.saved = True
            return {"provider": provider, "connected": True, "base_url": "https://git.example/api/v1"}

    store = FakeStore()
    monkeypatch.setattr(routes, "_forge_store", lambda request: store)
    monkeypatch.setattr(routes, "verify_forge_connection", lambda connection, provider: {"account": "alice"})

    result = routes.connect_forge(
        "gitea",
        routes.ForgeConnectionIn(token="replacement-token-value"),
        None,
        SimpleNamespace(user_id="alice"),
    )

    assert store.saved is True
    assert result["connected"] is True
    assert result["account"] == "alice"


def test_self_hosted_forge_requires_https_and_host_allowlist(tmp_path):
    store = ForgeConnectionStore(tmp_path / "db.sqlite3", "secret", allowed_hosts=["git.example.test"])
    assert store.validate_base_url("gitea", "https://git.example.test") == "https://git.example.test/api/v1"
    assert store.validate_base_url("gitlab", "https://git.example.test") == "https://git.example.test/api/v4"
    with pytest.raises(RepositoryHubError, match="allowlisted"):
        store.validate_base_url("gitea", "https://other.example.test")
    with pytest.raises(RepositoryHubError, match="HTTPS"):
        store.validate_base_url("forgejo", "http://git.example.test")
    with pytest.raises(RepositoryHubError):
        store.validate_base_url("gitlab", "https://attacker.example/api/v4")
    assert store.validate_base_url("gitea", "https://git.example.test:443") == "https://git.example.test:443/api/v1"
    with pytest.raises(RepositoryHubError, match="Non-standard HTTPS ports"):
        store.validate_base_url("gitea", "https://git.example.test:8443")

    custom_port_store = ForgeConnectionStore(
        tmp_path / "custom-port.sqlite3", "secret",
        allowed_hosts=["git.example.test:8443"],
    )
    assert custom_port_store.validate_base_url(
        "gitea", "https://git.example.test:8443"
    ) == "https://git.example.test:8443/api/v1"
    with pytest.raises(RepositoryHubError, match="allowlisted"):
        custom_port_store.validate_base_url("gitea", "https://git.example.test:9443")
    with pytest.raises(RepositoryHubError, match="invalid port"):
        store.validate_base_url("gitea", "https://git.example.test:0")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _git(root, "config", "user.email", "tests@example.invalid")
    _git(root, "config", "user.name", "Rama tests")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / "app.py").write_text("def hello():\n    return 'hello'\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_app.py").write_text("def test_hello():\n    assert True\n", encoding="utf-8")
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")
    (root / "package-lock.json").write_text("{}\n", encoding="utf-8")
    (root / ".env").write_text("API_TOKEN=do-not-send-this\n", encoding="utf-8")
    (root / "private_config.py").write_text("API_TOKEN = \"hardcoded-token-value-123456789\"\\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "initial")
    return root


def test_git_overview_quality_and_copilot_context_are_bounded(tmp_path):
    root = _repo(tmp_path)
    overview = git_overview(root)
    assert overview["branch"]
    assert overview["head_commit"]
    report = quality_report(root)
    assert report["score"] <= 100
    assert "high" in report["counts"]
    assert any(f["category"] == "possible-hardcoded-credential" and f["path"] == "private_config.py" for f in report["findings"])
    assert "hardcoded-token-value-123456789" not in str(report["findings"])
    context = copilot_context(root, "Explain the architecture")
    assert "app.py" in context["prompt"]
    assert ".env" not in context["prompt"]
    assert "do-not-send-this" not in context["prompt"]
    assert "hardcoded-token-value-123456789" not in context["prompt"]
    assert "[REDACTED]" in context["context"]["source_snippets"]["private_config.py"]


def test_bisect_plan_validates_commits_and_does_not_change_repo(tmp_path):
    root = _repo(tmp_path)
    good = _git(root, "rev-parse", "HEAD")
    (root / "app.py").write_text("def hello():\n    raise RuntimeError('regression')\n", encoding="utf-8")
    _git(root, "add", "app.py")
    _git(root, "commit", "-m", "regression")
    bad = _git(root, "rev-parse", "HEAD")
    status_before = _git(root, "status", "--short")
    plan = regression_plan(root, good, bad)
    assert plan["candidate_count"] == 1
    assert plan["guided_bisect_supported"] is True
    assert plan["bisect_strategy"] == "first-parent integration path"
    assert plan["execution_mode"] == "manual-plan-only"
    assert _git(root, "status", "--short") == status_before


def test_bisect_guidance_uses_first_parent_integration_path(tmp_path):
    root = _repo(tmp_path)
    good = _git(root, "rev-parse", "HEAD")
    _git(root, "branch", "-m", "main")

    _git(root, "checkout", "-b", "side")
    (root / "side.txt").write_text("side branch change\n", encoding="utf-8")
    _git(root, "add", "side.txt")
    _git(root, "commit", "-m", "side-branch-change")
    side_commit = _git(root, "rev-parse", "HEAD")

    _git(root, "checkout", "main")
    (root / "main.txt").write_text("main branch change\n", encoding="utf-8")
    _git(root, "add", "main.txt")
    _git(root, "commit", "-m", "mainline-change")
    _git(root, "merge", "--no-ff", "side", "-m", "merge-side-branch")
    (root / "app.py").write_text("def hello():\n    raise RuntimeError('regression')\n", encoding="utf-8")
    _git(root, "add", "app.py")
    _git(root, "commit", "-m", "post-merge-regression")
    bad = _git(root, "rev-parse", "HEAD")

    plan = regression_plan(root, good, bad)
    candidates = plan["candidate_commits"]
    candidate_shas = {row[0] for row in candidates}
    subjects = [row[2] for row in candidates]
    assert side_commit not in candidate_shas
    assert subjects == ["mainline-change", "merge-side-branch", "post-merge-regression"]
    assert plan["bisect_strategy"] == "first-parent integration path"
    assert "integration boundary" in plan["safety_note"]


def test_bisect_guidance_is_disabled_for_truncated_ranges(tmp_path, monkeypatch):
    import rama_server.repository_hub as hub

    good = "a" * 40
    bad = "b" * 40
    rows = [f"{index:040x}\t{index:x}\tcommit-{index}" for index in range(501)]

    def fake_git_out(repo, *args):
        if args[0] == "rev-parse":
            return good if args[-1].startswith("a") else bad
        if args[0] == "merge-base":
            return ""
        if args[0] == "log":
            return "\n".join(rows)
        raise AssertionError(args)

    monkeypatch.setattr(hub, "git_out", fake_git_out)
    plan = regression_plan(tmp_path, good, bad)
    assert plan["candidate_count"] == 501
    assert plan["candidate_list_count"] == 500
    assert plan["truncated"] is True
    assert plan["guided_bisect_supported"] is False


def test_three_way_merge_preview_clean_and_conflict():
    clean = merge_preview("line one\nline two\n", "line one changed\nline two\n",
                          "line one\nline two changed\n")
    assert clean["clean"] is True
    conflict = merge_preview("same\n", "ours\n", "theirs\n")
    assert conflict["has_conflicts"] is True
    assert "<<<<<<<" in conflict["merged_text"]
    assert conflict["mode"] == "preview-only"


def test_forge_delete_is_idempotent(tmp_path):
    store = ForgeConnectionStore(tmp_path / "db.sqlite3", "secret", allowed_hosts=[])
    assert store.delete("alice", "gitea") is False


def test_forge_pull_request_detail_normalizes_gitea_files_reviews_and_comments(monkeypatch):
    import rama_server.repository_hub as hub
    def fake_get(connection, provider, path, query=None):
        if path.endswith('/pulls/7'):
            return {'number': 7, 'title': 'Improve docs', 'body': 'Please review', 'state': 'open', 'html_url': 'https://git.example/pull/7', 'user': {'login': 'alice'}, 'base': {'ref': 'main'}, 'head': {'ref': 'docs'}}
        if path.endswith('/files'):
            return [{'filename': 'README.md', 'status': 'modified', 'additions': 3, 'deletions': 1, 'patch': '@@ -1 +1 @@'}]
        if path.endswith('/reviews'):
            return [{'id': 4, 'state': 'APPROVED', 'body': 'Looks good', 'user': {'login': 'bob'}}]
        if path.endswith('/issues/7/comments'):
            return [{'id': 8, 'body': 'One note', 'user': {'login': 'carol'}}]
        if path.endswith('/pulls/7/comments'):
            return []
        raise AssertionError(path)
    monkeypatch.setattr(hub, 'forge_get', fake_get)
    result = forge_pull_request_detail({'base_url': 'https://git.example/api/v1', 'token': 'x'}, 'gitea', 'team', 'demo', 7)
    assert result['number'] == 7
    assert result['base_branch'] == 'main'
    assert result['files'][0]['filename'] == 'README.md'
    assert result['reviews'][0]['state'] == 'APPROVED'
    assert result['comments'][0]['author'] == 'carol'


def test_forge_review_uses_native_review_endpoint(monkeypatch):
    import rama_server.repository_hub as hub
    captured = {}
    def fake_write(connection, provider, path, body):
        captured.update(provider=provider, path=path, body=body)
        return {'id': 42}
    monkeypatch.setattr(hub, 'forge_write', fake_write)
    result = submit_forge_pull_request_review({'base_url': 'https://git.example/api/v1', 'token': 'x'}, 'forgejo', 'team', 'demo', 7, 'REQUEST_CHANGES', 'Please add a test.')
    assert result == {'submitted': True, 'event': 'REQUEST_CHANGES', 'id': 42}
    assert captured['path'] == '/repos/team/demo/pulls/7/reviews'
    assert captured['body']['event'] == 'REQUEST_CHANGES'


def test_pull_request_review_body_is_required_and_bounded():
    with pytest.raises(RepositoryHubError, match='1–10,000'):
        submit_forge_pull_request_review({'base_url': 'https://git.example/api/v1', 'token': 'x'}, 'forgejo', 'team', 'demo', 7, 'COMMENT', '   ')


def test_gitlab_merge_request_uses_iid_not_global_database_id(monkeypatch):
    import rama_server.repository_hub as hub
    captured = {}
    def fake_get(connection, provider, path, query=None):
        captured.update(provider=provider, path=path, query=query)
        return [{'id': 12345, 'iid': 9, 'title': 'MR', 'state': 'opened',
                 'web_url': 'https://gitlab.example/team/demo/-/merge_requests/9'}]
    monkeypatch.setattr(hub, 'forge_get', fake_get)
    rows = list_forge_pull_requests(
        {'base_url': 'https://gitlab.com/api/v4', 'token': 'x'},
        'gitlab', 'team', 'demo',
    )
    assert rows[0]['id'] == 9
    assert captured['path'] == '/projects/team%2Fdemo/merge_requests'


def test_forge_review_allows_approval_without_comment(monkeypatch):
    import rama_server.repository_hub as hub
    captured = {}
    def fake_write(connection, provider, path, body):
        captured.update(path=path, body=body)
        return {'id': 43}
    monkeypatch.setattr(hub, 'forge_write', fake_write)
    result = submit_forge_pull_request_review(
        {'base_url': 'https://git.example/api/v1', 'token': 'x'},
        'forgejo', 'team', 'demo', 7, 'APPROVE', '')
    assert result['submitted'] is True
    assert captured['body'] == {'event': 'APPROVE', 'body': ''}


def test_three_way_merge_preview_rejects_excessive_line_counts():
    base = "same\n" * 20_001
    with pytest.raises(RepositoryHubError, match="20,000-line"):
        merge_preview(base, base + "ours\n", base + "theirs\n")


def test_github_list_pages_follows_link_header_and_reports_cap(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []

    def fake_request(token, method, path, query, payload):
        page = query["page"]
        calls.append(page)
        rows = [{"id": page * 10 + index} for index in range(2)]
        link = '<https://api.github.com/repos/team/demo/issues?page=2>; rel="next"' if page < 4 else ""
        return rows, 200, {"Link": link}

    monkeypatch.setattr(routes, "github_repository_request", fake_request)
    items, truncated = routes._github_list_pages(
        "github-token", "/repos/team/demo/issues", max_pages=3, per_page=2,
    )

    assert calls == [1, 2, 3]
    assert [item["id"] for item in items] == [10, 11, 20, 21, 30, 31]
    assert truncated is True


def test_github_list_pages_stops_when_link_header_has_no_next(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []

    def fake_request(token, method, path, query, payload):
        calls.append(query["page"])
        return [{"id": 1}], 200, {}

    monkeypatch.setattr(routes, "github_repository_request", fake_request)
    items, truncated = routes._github_list_pages("github-token", "/repos/team/demo/pulls/7/files")

    assert items == [{"id": 1}]
    assert truncated is False
    assert calls == [1]


def test_github_list_pages_rejects_non_list_payload(monkeypatch):
    from rama_server.routers import repository_hub as routes

    monkeypatch.setattr(
        routes, "github_repository_request",
        lambda *args: ({"message": "invalid"}, 200, {}),
    )
    with pytest.raises(RepositoryHubError, match="invalid paginated list"):
        routes._github_list_pages("github-token", "/repos/team/demo/pulls/7/files")


def test_bitbucket_pipeline_jobs_route_lists_steps_with_uuid_and_state(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "bitbucket-token"},
    )

    def fake_get(connection, provider, path, query=None):
        calls.append((connection["token"], provider, path, query))
        return {
            "page": 1, "size": 2, "pagelen": 100,
            "values": [
                {
                    "uuid": "{12345678-1234-4234-8234-123456789abc}",
                    "name": "Build and test",
                    "started_on": "2026-12-25T01:00:00Z",
                    "completed_on": "2026-12-25T01:04:00Z",
                    "state": {"name": "COMPLETED", "result": {"name": "SUCCESSFUL"}},
                    "links": {"html": {"href": "https://bitbucket.org/team/demo/pipelines/results/44/steps/1"}},
                },
                {
                    "uuid": "{12345678-1234-4234-8234-123456789abd}",
                    "name": "Deploy",
                    "state": {"name": "IN_PROGRESS"},
                },
            ],
        }

    monkeypatch.setattr(routes, "forge_get", fake_get)
    result = routes.forge_pipeline_jobs(
        "bitbucket", "team/demo",
        "{12345678-1234-4234-8234-123456789abc}", None, None,
    )

    assert result["count"] == 2
    assert result["total_count"] == 2
    assert result["truncated"] is False
    assert result["items"][0] == {
        "id": "{12345678-1234-4234-8234-123456789abc}",
        "name": "Build and test", "status": "completed", "conclusion": "success",
        "started_at": "2026-12-25T01:00:00Z", "completed_at": "2026-12-25T01:04:00Z",
        "html_url": "https://bitbucket.org/team/demo/pipelines/results/44/steps/1",
        "steps": [],
    }
    assert result["items"][1]["status"] == "in_progress"
    assert calls == [(
        "bitbucket-token", "bitbucket",
        "/repositories/team/demo/pipelines/%7B12345678-1234-4234-8234-123456789abc%7D/steps",
        {"pagelen": 100, "page": 1},
    )]


def test_bitbucket_pipeline_jobs_route_rejects_invalid_uuid(monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda *args: (_ for _ in ()).throw(AssertionError("must reject before using credentials")),
    )
    with pytest.raises(HTTPException) as exc:
        routes.forge_pipeline_jobs("bitbucket", "team/demo", "not-a-uuid", None, None)
    assert exc.value.status_code == 422


def test_bitbucket_pipeline_jobs_route_reports_truncation_without_total_count(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "bitbucket-token"},
    )
    def fake_get(connection, provider, path, query=None):
        calls.append(query["page"])
        return {
            "page": query["page"], "pagelen": 100,
            "next": "https://api.bitbucket.org/2.0/repositories/team/demo/pipelines/id/steps/?page=2",
            "values": [{"uuid": "step-" + str(query["page"])}],
        }
    monkeypatch.setattr(routes, "forge_get", fake_get)

    result = routes.forge_pipeline_jobs(
        "bitbucket", "team/demo",
        "{12345678-1234-4234-8234-123456789abc}", None, None,
    )

    assert result["truncated"] is True
    assert result["count"] == 10
    assert calls == list(range(1, 11))


def test_bitbucket_pipeline_jobs_route_pages_steps_and_reports_truncation(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "bitbucket-token"},
    )

    def fake_get(connection, provider, path, query=None):
        calls.append(query["page"])
        return {
            "page": query["page"], "pagelen": 100, "size": 1001,
            "next": "https://api.bitbucket.org/2.0/repositories/team/demo/pipelines/id/steps/?page=2",
            "values": [{"uuid": "{" + f"{query['page']:08d}-1234-4234-8234-123456789abc" + "}"}],
        }

    monkeypatch.setattr(routes, "forge_get", fake_get)
    result = routes.forge_pipeline_jobs(
        "bitbucket", "team/demo",
        "{12345678-1234-4234-8234-123456789abc}", None, None,
    )

    assert result["count"] == 10
    assert result["truncated"] is True
    assert calls == list(range(1, 11))


def test_forge_repository_route_passes_page_to_github_and_reports_next_page(monkeypatch):
    from rama_server.routers import repository_hub as routes

    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "github-token"},
    )
    monkeypatch.setattr(
        routes, "list_user_repositories",
        lambda token, page: ([{"id": page, "full_name": "team/repo-" + str(page)}], page < 3),
    )

    result = routes.forge_repositories("github", None, 2, None)

    assert result == {
        "items": [{
            "id": 2, "full_name": "team/repo-2", "name": None, "description": None,
            "html_url": None, "default_branch": None, "updated_at": None, "private": False,
        }],
        "count": 1, "has_more": True, "page": 2,
    }


def test_forge_repository_route_rejects_page_outside_range():
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    with pytest.raises(HTTPException) as exc:
        routes.forge_repositories("gitea", None, 101, None)
    assert exc.value.status_code == 422


def test_gitlab_pipeline_jobs_route_uses_native_jobs_api(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "gitlab-token"},
    )
    def fake_get(connection, provider, path, query=None):
        calls.append((connection["token"], provider, path, query))
        return [{
            "id": 1201, "name": "unit tests", "stage": "test",
            "status": "failed", "started_at": "2026-12-25T01:00:00Z",
            "finished_at": "2026-12-25T01:03:00Z",
            "web_url": "https://gitlab.example/group/sub/demo/-/jobs/1201",
            "failure_reason": "script_failure", "allow_failure": False,
        }]
    monkeypatch.setattr(routes, "forge_get", fake_get)

    result = routes.forge_pipeline_jobs(
        "gitlab", "group/sub/demo", 77, None, None,
    )

    assert result["count"] == 1
    assert result["items"][0] == {
        "id": 1201, "name": "unit tests", "stage": "test", "status": "failed",
        "conclusion": "failed", "started_at": "2026-12-25T01:00:00Z",
        "completed_at": "2026-12-25T01:03:00Z",
        "html_url": "https://gitlab.example/group/sub/demo/-/jobs/1201",
        "steps": [], "failure_reason": "script_failure", "allow_failure": False,
    }
    assert calls == [(
        "gitlab-token", "gitlab",
        "/projects/group%2Fsub%2Fdemo/pipelines/77/jobs",
        {"per_page": 100, "page": 1, "include_retried": "true"},
    )]


@pytest.mark.parametrize("provider", ["gitea", "forgejo"])
def test_gitea_and_forgejo_pipeline_jobs_route_uses_native_actions_api(monkeypatch, provider):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, selected_provider: {"token": selected_provider + "-token"},
    )

    def fake_get(connection, selected_provider, path, query=None):
        calls.append((connection["token"], selected_provider, path, query))
        if query["page"] == 1:
            return {
                "total_count": 101,
                "jobs": [{
                    "id": index + 1, "name": "test-" + str(index),
                    "status": "success", "conclusion": "success",
                    "started_at": "2026-12-25T01:00:00Z",
                    "completed_at": "2026-12-25T01:01:00Z",
                    "html_url": "https://forge.example/job/" + str(index + 1),
                    "steps": [{"name": "pytest", "status": "success", "conclusion": "success"}],
                } for index in range(100)],
            }
        return {
            "total_count": 101,
            "jobs": [{
                "id": 101, "name": "final-check", "status": "failure",
                "conclusion": "failure", "started_at": None, "completed_at": None,
                "url": "https://forge.example/job/101",
                "steps": [],
            }],
        }

    monkeypatch.setattr(routes, "forge_get", fake_get)
    result = routes.forge_pipeline_jobs(provider, "team/demo", 55, None, None)

    assert result["count"] == 101
    assert result["total_count"] == 101
    assert result["truncated"] is False
    assert result["items"][0]["name"] == "test-0"
    assert result["items"][0]["steps"][0]["name"] == "pytest"
    assert result["items"][-1]["html_url"] == "https://forge.example/job/101"
    assert calls == [
        (
            provider + "-token", provider,
            "/repos/team/demo/actions/runs/55/jobs",
            {"page": 1, "limit": 100, "sort": "id", "order": "asc"},
        ),
        (
            provider + "-token", provider,
            "/repos/team/demo/actions/runs/55/jobs",
            {"page": 2, "limit": 100, "sort": "id", "order": "asc"},
        ),
    ]


@pytest.mark.parametrize("provider", ["gitea", "forgejo"])
def test_gitea_and_forgejo_pipeline_jobs_route_reports_page_cap(monkeypatch, provider):
    from rama_server.routers import repository_hub as routes

    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, selected_provider: {"token": "forge-token"},
    )
    def fake_get(connection, selected_provider, path, query=None):
        return {"total_count": 1200, "jobs": [
            {"id": (query["page"] - 1) * 100 + index + 1, "name": "job"}
            for index in range(100)
        ]}
    monkeypatch.setattr(routes, "forge_get", fake_get)

    result = routes.forge_pipeline_jobs(provider, "team/demo", 55, None, None)

    assert result["count"] == 1000
    assert result["total_count"] == 1200
    assert result["truncated"] is True


def test_pipeline_jobs_route_rejects_non_positive_ids():
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    with pytest.raises(HTTPException) as exc:
        routes.forge_pipeline_jobs("github", "team/demo", 0, None, None)
    assert exc.value.status_code == 422


def test_github_pipeline_jobs_route_paginates_jobs_envelope(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "github-token"},
    )
    def fake_request(token, method, path, query, payload):
        calls.append((method, path, query))
        if query["page"] == 1:
            return {
                "total_count": 101,
                "jobs": [{
                    "id": index + 1, "name": "build-" + str(index),
                    "status": "completed", "conclusion": "success",
                    "steps": [{"name": "compile", "status": "completed", "conclusion": "success"}],
                } for index in range(100)],
            }, 200, {"Link": '<https://api.github.com/repos/team/demo/actions/runs/77/jobs?page=2>; rel="next"'}
        return {
            "total_count": 101,
            "jobs": [{
                "id": 101, "name": "deploy", "status": "completed",
                "conclusion": "success", "steps": [],
            }],
        }, 200, {}

    monkeypatch.setattr(routes, "github_repository_request", fake_request)
    result = routes.forge_pipeline_jobs("github", "team/demo", 77, None, None)

    assert result["count"] == 101
    assert result["total_count"] == 101
    assert result["truncated"] is False
    assert result["items"][-1]["name"] == "deploy"
    assert calls == [
        ("GET", "/repos/team/demo/actions/runs/77/jobs", {"per_page": 100, "page": 1}),
        ("GET", "/repos/team/demo/actions/runs/77/jobs", {"per_page": 100, "page": 2}),
    ]


def test_gitlab_pipeline_jobs_route_reports_ten_page_cap(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "gitlab-token"},
    )
    def fake_get(connection, provider, path, query=None):
        calls.append(query["page"])
        return [{"id": (query["page"] - 1) * 100 + index + 1, "name": "test"} for index in range(100)]
    monkeypatch.setattr(routes, "forge_get", fake_get)

    result = routes.forge_pipeline_jobs("gitlab", "team/demo", 77, None, None)

    assert result["count"] == 1000
    assert result["truncated"] is True
    assert calls == list(range(1, 11))


def test_github_pull_request_review_submits_validated_inline_comments(monkeypatch):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(routes, "_forge_connection", lambda request, principal, provider: {"token": "github-token"})
    def fake_request(token, method, path, query, payload):
        calls.append((token, method, path, query, payload))
        if method == "GET":
            return [{
                "filename": "src/app.py",
                "patch": "@@ -41,2 +41,2 @@\n context\n-old\n+new",
            }], 200, {}
        return {"id": 55}, 200, {}
    monkeypatch.setattr(routes, "github_repository_request", fake_request)

    body = routes.PullRequestReviewIn(
        event="COMMENT",
        body="Inline comments are attached below.",
        comments=[{
            "path": "src/app.py",
            "line": 42,
            "side": "RIGHT",
            "body": "Please handle the empty input case.",
        }],
    )
    result = routes.submit_pull_request_review("github", "team/demo", 7, body, None, None)

    assert result == {
        "submitted": True,
        "event": "COMMENT",
        "id": 55,
        "inline_comments_submitted": 1,
    }
    assert calls[0][1:3] == ("GET", "/repos/team/demo/pulls/7/files")
    assert calls[1][1:3] == ("POST", "/repos/team/demo/pulls/7/reviews")
    assert calls[1][4]["comments"] == [{
        "path": "src/app.py",
        "line": 42,
        "side": "RIGHT",
        "body": "Please handle the empty input case.",
    }]


def test_github_pull_request_review_rejects_inline_comments_outside_changed_files(monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(routes, "_forge_connection", lambda request, principal, provider: {"token": "github-token"})
    def fake_request(token, method, path, query, payload):
        calls.append((method, path))
        return ([{"filename": "src/app.py"}], 200, {})
    monkeypatch.setattr(routes, "github_repository_request", fake_request)

    body = routes.PullRequestReviewIn(
        event="COMMENT",
        body="Review summary",
        comments=[{"path": "README.md", "line": 3, "body": "This file was not changed."}],
    )
    with pytest.raises(HTTPException) as exc:
        routes.submit_pull_request_review("github", "team/demo", 7, body, None, None)

    assert exc.value.status_code == 422
    assert calls == [("GET", "/repos/team/demo/pulls/7/files")]


def test_github_pull_request_review_rejects_line_not_present_in_diff(monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(routes, "_forge_connection", lambda request, principal, provider: {"token": "github-token"})
    def fake_request(token, method, path, query, payload):
        calls.append((method, path))
        if method == "GET":
            return [{
                "filename": "src/app.py",
                "patch": "@@ -41,2 +41,2 @@\n context\n-old\n+new",
            }], 200, {}
        return {"id": 56}, 200, {}
    monkeypatch.setattr(routes, "github_repository_request", fake_request)

    body = routes.PullRequestReviewIn(
        event="COMMENT",
        body="Review summary",
        comments=[{"path": "src/app.py", "line": 999, "side": "RIGHT", "body": "Not in this diff."}],
    )
    with pytest.raises(HTTPException) as exc:
        routes.submit_pull_request_review("github", "team/demo", 7, body, None, None)

    assert exc.value.status_code == 422
    assert "present in the pull-request diff" in exc.value.detail
    assert calls == [("GET", "/repos/team/demo/pulls/7/files")]


def test_github_pull_request_review_rejects_line_and_side_not_present_in_diff(monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(routes, "_forge_connection", lambda request, principal, provider: {"token": "github-token"})
    def fake_request(token, method, path, query, payload):
        calls.append((method, path))
        if method == "GET":
            return [{
                "filename": "src/app.py",
                "patch": "@@ -41,2 +50,2 @@\n context\n-old\n+new",
            }], 200, {}
        return {"id": 56}, 200, {}
    monkeypatch.setattr(routes, "github_repository_request", fake_request)

    body = routes.PullRequestReviewIn(
        event="COMMENT",
        body="Review summary",
        comments=[{"path": "src/app.py", "line": 42, "side": "RIGHT", "body": "Invalid old-side position."}],
    )
    with pytest.raises(HTTPException) as exc:
        routes.submit_pull_request_review("github", "team/demo", 7, body, None, None)

    assert exc.value.status_code == 422
    assert "present in the pull-request diff" in exc.value.detail
    assert calls == [("GET", "/repos/team/demo/pulls/7/files")]


def test_non_github_forges_reject_unsupported_inline_review_comments(monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    monkeypatch.setattr(routes, "_forge_connection", lambda request, principal, provider: {"token": "forge-token"})
    body = routes.PullRequestReviewIn(
        event="COMMENT",
        comments=[{"path": "src/app.py", "line": 3, "body": "Inline note."}],
    )
    with pytest.raises(HTTPException) as exc:
        routes.submit_pull_request_review("gitlab", "team/demo", 7, body, None, None)

    assert exc.value.status_code == 501


def test_inline_review_comment_rejects_unsafe_paths_and_invalid_line_numbers():
    from pydantic import ValidationError
    from rama_server.routers.repository_hub import PullRequestInlineCommentIn

    with pytest.raises(ValidationError):
        PullRequestInlineCommentIn(path="../secrets.txt", line=1, body="unsafe")
    with pytest.raises(ValidationError):
        PullRequestInlineCommentIn(path="src/app.py", line=0, body="invalid")
    with pytest.raises(ValidationError):
        PullRequestInlineCommentIn(path="src/unsafe\nname.py", line=1, body="control character")


def test_github_comment_review_requires_a_summary_even_with_inline_comments(monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(routes, "_forge_connection", lambda request, principal, provider: {"token": "github-token"})
    monkeypatch.setattr(
        routes, "github_repository_request",
        lambda *args: calls.append(args) or ({"id": 1}, 200, {}),
    )
    body = routes.PullRequestReviewIn(
        event="COMMENT",
        body="",
        comments=[{"path": "src/app.py", "line": 2, "body": "Inline note."}],
    )
    with pytest.raises(HTTPException) as exc:
        routes.submit_pull_request_review("github", "team/demo", 7, body, None, None)

    assert exc.value.status_code == 422
    assert calls == []


def test_worktree_list_reports_clean_and_dirty_task_state(tmp_path, monkeypatch):
    from rama_server.routers import repository_hub as routes

    isolation_root = (tmp_path / "isolated").resolve()
    clean = isolation_root / "task-clean"
    dirty = isolation_root / "task-dirty"
    isolation_root.mkdir()
    clean.mkdir()
    dirty.mkdir()

    class FakeManager:
        iso_root = isolation_root

        def list_worktrees(self, repo_path):
            return [str(tmp_path / "registered"), str(isolation_root), str(clean), str(dirty)]

        def owns(self, path):
            candidate = Path(path).resolve()
            return candidate == isolation_root or isolation_root in candidate.parents

        def inspect(self, path):
            if Path(path).name == "task-dirty":
                return {"dirty": True, "change_count": 3}
            return {"dirty": False, "change_count": 0}

    monkeypatch.setattr(routes, "_repo", lambda request, repo_id, principal: {"path": str(tmp_path / "repo")})
    monkeypatch.setattr(routes, "_worktree_manager", lambda request, principal, repo_id: FakeManager())

    result = routes.list_worktrees("repo", None, None)

    assert result["count"] == 2
    assert result["items"] == [
        {"id": "task-clean", "path": str(clean), "dirty": False, "change_count": 0},
        {"id": "task-dirty", "path": str(dirty), "dirty": True, "change_count": 3},
    ]


def test_worktree_remove_maps_dirty_worktree_refusal_to_conflict(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes
    from rama_server.v5.eng.worktrees import WorktreeError

    class FakeManager:
        def remove(self, repo_path, worktree_id):
            raise WorktreeError(
                "Worktree contains uncommitted or untracked changes. Commit or copy them elsewhere before removing the task worktree."
            )

    monkeypatch.setattr(routes, "_repo", lambda request, repo_id, principal: {"path": str(tmp_path / "repo")})
    monkeypatch.setattr(routes, "_worktree_manager", lambda request, principal, repo_id: FakeManager())

    with pytest.raises(HTTPException) as exc:
        routes.remove_worktree("repo", "task-dirty", None, None)

    assert exc.value.status_code == 409
    assert "uncommitted or untracked changes" in exc.value.detail


def test_worktree_file_routes_read_write_and_require_hash_for_replacement(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes
    from rama_server.v5.eng.worktrees import WorktreeManager

    root = _repo(tmp_path)
    base = _git(root, "rev-parse", "HEAD")
    manager = WorktreeManager(tmp_path / "isolated")
    worktree = manager.add(root, "task-route", base)

    monkeypatch.setattr(
        routes, "_repo",
        lambda request, repo_id, principal: {"path": str(root)},
    )
    monkeypatch.setattr(
        routes, "_worktree_manager",
        lambda request, principal, repo_id: manager,
    )

    missing = routes.read_worktree_file("repo", "task-route", "src/merged.py", None, None)
    assert missing["exists"] is False
    assert missing["content"] == ""

    created = routes.write_worktree_file(
        "repo", "task-route",
        routes.WorktreeFileIn(path="src/merged.py", content="print('merged')\n"),
        None, None,
    )
    assert created["dirty"] is True
    loaded = routes.read_worktree_file("repo", "task-route", "src/merged.py", None, None)
    assert loaded["content"] == "print('merged')\n"

    with pytest.raises(HTTPException) as exc:
        routes.write_worktree_file(
            "repo", "task-route",
            routes.WorktreeFileIn(path="src/merged.py", content="stale replacement\n"),
            None, None,
        )
    assert exc.value.status_code == 409
    assert (worktree / "src" / "merged.py").read_text(encoding="utf-8") == "print('merged')\n"

    saved = routes.write_worktree_file(
        "repo", "task-route",
        routes.WorktreeFileIn(
            path="src/merged.py", content="resolved replacement\n",
            expected_sha256=loaded["sha256"],
        ),
        None, None,
    )
    assert saved["sha256"] != loaded["sha256"]
    assert (worktree / "src" / "merged.py").read_text(encoding="utf-8") == "resolved replacement\n"
    assert not (root / "src").exists()


def test_worktree_file_route_model_rejects_git_metadata_and_traversal():
    from pydantic import ValidationError
    from rama_server.routers.repository_hub import WorktreeFileIn

    for path in ("../outside.txt", "/etc/passwd", ".git/config", "src//file.py", "src\\file.py"):
        with pytest.raises(ValidationError):
            WorktreeFileIn(path=path, content="not allowed")


def test_gitlab_nested_namespace_is_encoded_for_merge_request_and_pipeline_api(monkeypatch):
    import rama_server.repository_hub as hub

    calls = []

    def fake_get(connection, provider, path, query=None):
        calls.append((provider, path, query))
        if path.endswith("/merge_requests"):
            return [{"iid": 9, "title": "Nested group MR", "state": "opened"}]
        if path.endswith("/pipelines"):
            return [{"id": 12, "status": "success", "ref": "main"}]
        raise AssertionError(path)

    monkeypatch.setattr(hub, "forge_get", fake_get)
    connection = {"base_url": "https://git.example/api/v4", "token": "token"}

    prs = hub.list_forge_pull_requests(connection, "gitlab", "group/subgroup", "demo")
    pipelines = hub.list_forge_pipelines(connection, "gitlab", "group/subgroup", "demo")

    assert prs[0]["id"] == 9
    assert pipelines[0]["id"] == 12
    assert calls[0][1] == "/projects/group%2Fsubgroup%2Fdemo/merge_requests"
    assert calls[1][1] == "/projects/group%2Fsubgroup%2Fdemo/pipelines"


def test_forge_repository_route_parser_supports_only_nested_gitlab_namespaces():
    from fastapi import HTTPException
    from rama_server.routers.repository_hub import _parse_forge_repository

    assert _parse_forge_repository("gitlab", "group/subgroup/demo") == ("group/subgroup", "demo")
    assert _parse_forge_repository("gitlab", "team/demo") == ("team", "demo")
    assert _parse_forge_repository("github", "team/demo") == ("team", "demo")
    with pytest.raises(HTTPException):
        _parse_forge_repository("github", "team/subgroup/demo")
    with pytest.raises(HTTPException):
        _parse_forge_repository("gitlab", "group/../demo")
    with pytest.raises(HTTPException):
        _parse_forge_repository("gitlab", "group")


def test_gitlab_pipeline_controls_use_native_retry_and_cancel_endpoints(monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "gitlab-token"},
    )
    monkeypatch.setattr(
        routes, "forge_write",
        lambda connection, provider, path, body:
            calls.append((connection, provider, path, body))
            or {"id": 42, "status": "pending"},
    )

    retry = routes.forge_pipeline_action(
        "gitlab", "group/subgroup/demo", 42, "rerun-failed", None, None,
    )
    cancel = routes.forge_pipeline_action(
        "gitlab", "group/subgroup/demo", 42, "cancel", None, None,
    )

    assert retry["ok"] is True
    assert cancel["ok"] is True
    assert calls == [
        (
            {"token": "gitlab-token"}, "gitlab",
            "/projects/group%2Fsubgroup%2Fdemo/pipelines/42/retry", {},
        ),
        (
            {"token": "gitlab-token"}, "gitlab",
            "/projects/group%2Fsubgroup%2Fdemo/pipelines/42/cancel", {},
        ),
    ]

    with pytest.raises(HTTPException) as exc:
        routes.forge_pipeline_action(
            "gitlab", "group/subgroup/demo", 42, "rerun-all", None, None,
        )
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as bad_id:
        routes.forge_pipeline_action(
            "gitlab", "group/subgroup/demo", 0, "cancel", None, None,
        )
    assert bad_id.value.status_code == 422
    assert len(calls) == 2


def test_forge_connection_verification_rejects_invalid_tokens_before_http(monkeypatch):
    import rama_server.repository_hub as hub

    calls = []
    monkeypatch.setattr(
        hub, "forge_get",
        lambda *args, **kwargs: calls.append((args, kwargs)) or {"login": "should-not-be-used"},
    )
    with pytest.raises(RepositoryHubError, match="control characters"):
        hub.verify_forge_connection(
            {"base_url": "https://git.example/api/v1", "token": "valid-looking-token\ninjected"},
            "gitea",
        )
    assert calls == []


def test_connect_forge_rejects_control_characters_before_identity_verification(monkeypatch):
    from fastapi import HTTPException
    from types import SimpleNamespace
    from rama_server.routers import repository_hub as routes

    class FakeStore:
        saved = False

        def validate_base_url(self, provider, base_url):
            return "https://git.example/api/v1"

        def save(self, *args):
            self.saved = True
            raise AssertionError("an invalid token must not be persisted")

    store = FakeStore()
    verified = []
    monkeypatch.setattr(routes, "_forge_store", lambda request: store)
    monkeypatch.setattr(
        routes, "verify_forge_connection",
        lambda *args: verified.append(args) or {"account": "alice"},
    )

    with pytest.raises(HTTPException) as exc:
        routes.connect_forge(
            "gitea",
            routes.ForgeConnectionIn(token="replacement-token\ninjected"),
            None,
            SimpleNamespace(user_id="alice"),
        )

    assert exc.value.status_code == 400
    assert verified == []
    assert store.saved is False


def test_bitbucket_pipeline_list_normalizes_uuid_state_and_result(monkeypatch):
    import rama_server.repository_hub as hub

    monkeypatch.setattr(
        hub, "forge_get",
        lambda *args, **kwargs: {"values": [{
            "uuid": "{12345678-1234-4234-8234-123456789abc}",
            "build_number": 19,
            "state": {"name": "COMPLETED", "result": {"name": "SUCCESSFUL"}},
            "target": {"ref_name": "main"},
            "links": {"html": {"href": "https://bitbucket.org/team/demo/pipelines/results/19"}},
            "created_on": "2026-12-25T00:00:00Z",
        }]},
    )
    rows = list_forge_pipelines(
        {"base_url": "https://api.bitbucket.org/2.0", "token": "bitbucket-token"},
        "bitbucket", "team", "demo",
    )
    assert rows == [{
        "id": "{12345678-1234-4234-8234-123456789abc}",
        "name": "19",
        "status": "completed",
        "conclusion": "success",
        "branch": "main",
        "url": "https://bitbucket.org/team/demo/pipelines/results/19",
        "created_at": "2026-12-25T00:00:00Z",
    }]


def test_bitbucket_stop_uses_uuid_and_native_stop_endpoint(monkeypatch):
    from fastapi import HTTPException
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, provider: {"token": "bitbucket-token"},
    )
    monkeypatch.setattr(
        routes, "forge_write",
        lambda connection, provider, path, body: calls.append((provider, path, body)) or {},
    )
    result = routes.forge_pipeline_action(
        "bitbucket", "team/demo", "{12345678-1234-4234-8234-123456789abc}",
        "cancel", None, None,
    )
    assert result["ok"] is True
    assert calls == [(
        "bitbucket",
        "/repositories/team/demo/pipelines/%7B12345678-1234-4234-8234-123456789abc%7D/stopPipeline",
        {},
    )]
    with pytest.raises(HTTPException) as bad_uuid:
        routes.forge_pipeline_action("bitbucket", "team/demo", "not-a-uuid", "cancel", None, None)
    assert bad_uuid.value.status_code == 422
    with pytest.raises(HTTPException) as bad_action:
        routes.forge_pipeline_action(
            "bitbucket", "team/demo", "{12345678-1234-4234-8234-123456789abc}",
            "rerun", None, None,
        )
    assert bad_action.value.status_code == 501


@pytest.mark.parametrize("provider", ["gitea", "forgejo"])
def test_gitea_and_forgejo_actions_controls_use_native_cancel_and_rerun(monkeypatch, provider):
    from rama_server.routers import repository_hub as routes

    calls = []
    monkeypatch.setattr(
        routes, "_forge_connection",
        lambda request, principal, selected_provider: {"token": selected_provider + "-token"},
    )
    monkeypatch.setattr(
        routes, "forge_write",
        lambda connection, selected_provider, path, body:
            calls.append((connection["token"], selected_provider, path, body)) or {},
    )
    canceled = routes.forge_pipeline_action(
        provider, "team/demo", "41", "cancel", None, None,
    )
    rerun = routes.forge_pipeline_action(
        provider, "team/demo", "42", "rerun", None, None,
    )
    assert canceled["ok"] is True
    assert rerun["ok"] is True
    assert calls == [
        (provider + "-token", provider, "/repos/team/demo/actions/runs/41/cancel", {}),
        (provider + "-token", provider, "/repos/team/demo/actions/runs/42/rerun", {}),
    ]
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as bad_id:
        routes.forge_pipeline_action(provider, "team/demo", "0", "cancel", None, None)
    assert bad_id.value.status_code == 422
