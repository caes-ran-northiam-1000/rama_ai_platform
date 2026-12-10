"""WP-22 tests — V5 eng workspace: repo intel + patch lifecycle + approval gate.

Covers:
- ``v5.eng.repo_intel.analyze_repo`` — file tree, language stats, entry
  points, git head, cache, error paths (read-only).
- ``v5.eng.patches.PatchStore`` — repo registry, patch lifecycle
  (proposed → in_review → approved/rejected/withdrawn), separation of
  duties on review, and the apply gate (v4 ApprovalService payload-hash
  binding + ``git apply`` execution on a real temp repo).
- HTTP surface ``/api/v5/eng/*`` — flag gating (404 while off), end-to-end
  propose → review → request-apply → approve → apply flow.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.eng import repo_intel
from rama_server.v5.eng.patches import (
    APPLY_ACTION_TYPE, EngApplyError, EngForbiddenError, EngNotFoundError,
    EngStateError, PatchStore,
)

_WS = {"ws-eng"}  # shared review workspace used by the fixtures
from rama_server.v4.missions.approvals import ApprovalService
from rama_server.v4.missions._common import Principal as V4Principal

from conftest import register


# ------------------------------------------------------------------ helpers

_GIT = shutil.which("git") or "git"


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run([_GIT, "-C", str(repo), *args],
                          capture_output=True, text=True, check=True)
    return proc.stdout.strip()


@pytest.fixture
def git_repo(tmp_path) -> Path:
    """A tiny real git repo: hello.py + package.json, one commit."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    (repo / "hello.py").write_text(
        'def main():\n    print("hi")\n\n\nif __name__ == "__main__":\n'
        '    main()\n')
    (repo / "package.json").write_text(
        json.dumps({"name": "x", "main": "index.js",
                    "scripts": {"start": "node index.js"}}))
    (repo / "index.js").write_text("console.log('x');\n")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "junk.js").write_text("x")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    return repo


def _v4p(user_id: str, *, admin: bool = False) -> V4Principal:
    return V4Principal(tenant_id="default", user_id=user_id,
                       workspace_ids=(), is_admin=admin)


@pytest.fixture
def approvals(tmp_path):
    svc = ApprovalService(tmp_path / "v4.sqlite3")
    yield svc
    svc.close()


@pytest.fixture
def store(tmp_path):
    s = PatchStore(tmp_path / "v5_eng.sqlite3", allowed_roots=[tmp_path])
    yield s
    s.close()


def _real_diff(repo_path: Path) -> str:
    """Produce a REAL ``git diff`` for the hello.py greeting change against
    HEAD, then restore the file (the patch itself is never auto-applied)."""
    target = repo_path / "hello.py"
    orig = target.read_text()
    assert 'print("hi")' in orig
    target.write_text(orig.replace('print("hi")', 'print("hello")'))
    # raw stdout — trailing newline is part of a valid unified diff
    diff = subprocess.run([_GIT, "-C", str(repo_path), "diff"],
                          capture_output=True, text=True,
                          check=True).stdout
    target.write_text(orig)
    assert diff.strip()
    return diff


def _mk_patch(store: PatchStore, repo, owner="u1",
              workspace_id: str | None = "ws-eng") -> dict:
    """``repo`` is a registered repo row (from register_repo) OR a path —
    paths are registered to ``owner`` first. Patches default to the shared
    ``ws-eng`` review workspace so a non-creator reviewer can see them."""
    repo_row = repo if isinstance(repo, dict) else \
        store.register_repo(owner, str(repo))
    return store.create_patch(
        owner, repo_row["id"], files_changed=["hello.py"],
        diff=_real_diff(Path(repo_row["path"])),
        rationale="improve greeting", verification_plan=["run hello.py"],
        workspace_id=workspace_id,
        workspace_ids=_WS if workspace_id else set(), is_admin=False)


def _approve_patch(store, patch, approvals, reviewer="u2", approver="u2"):
    store.submit_for_review(patch["id"], patch["created_by"])
    store.decide_review(patch["id"], reviewer, True, is_admin=False,
                        workspace_ids=_WS)


# ------------------------------------------------------------- repo_intel

def test_analyze_repo_tree_langs_entries(git_repo):
    res = repo_intel.analyze_repo(git_repo)
    assert res["is_git"] and res["head_commit"]
    assert res["branch"] in ("main", "master") or res["branch"]
    paths = {f["path"] for f in res["file_tree"]}
    assert "hello.py" in paths and "package.json" in paths
    assert "node_modules/junk.js" not in paths   # skipped dir
    assert res["language_stats"]["python"]["files"] == 1
    assert res["language_stats"]["javascript"]["files"] == 1
    kinds = {(e["path"], e["kind"]) for e in res["entry_points"]}
    assert ("hello.py", "python_main_guard") in kinds
    assert any(e["path"] == "package.json" for e in res["entry_points"])


def test_analyze_repo_ignores_symlinks(tmp_path):
    """Symlinked files/dirs must never be recorded or content-scanned —
    a link may point outside the repo."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "real.py").write_text('print("ok")\n')
    outside = tmp_path / "outside_secret.py"
    outside.write_text('if __name__ == "__main__":\n    pass\n')
    (repo / "link.py").symlink_to(outside)
    ext_dir = tmp_path / "extdir"
    ext_dir.mkdir()
    (ext_dir / "sneaky.py").write_text("x = 1\n")
    (repo / "linkdir").symlink_to(ext_dir, target_is_directory=True)
    res = repo_intel.analyze_repo(repo)
    paths = {f["path"] for f in res["file_tree"]}
    assert "real.py" in paths
    assert "link.py" not in paths and "linkdir/sneaky.py" not in paths
    # the external file's __main__ marker must not leak into findings
    assert all(e["path"] != "link.py" for e in res["entry_points"])


# ------------------------------------------------- repo registration policy

def _mk_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "T")
    (path / "a.txt").write_text("x")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "init")
    return path


def test_register_repo_rejects_traversal_and_escape(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    store = PatchStore(tmp_path / "eng.sqlite3", allowed_roots=[allowed])
    try:
        inside = _mk_git_repo(allowed / "repo")
        # '..' that stays inside the allowed root is fine
        ok = store.register_repo("u1", str(allowed / "repo" / ".." / "repo"))
        assert ok["path"] == str(inside.resolve())
        # traversal that escapes the allowed root is refused
        outside = _mk_git_repo(tmp_path / "outside" / "repo")
        with pytest.raises(EngForbiddenError):
            store.register_repo(
                "u1", str(allowed / ".." / "outside" / "repo"))
        # symlinked dir inside the allowed root pointing outside
        link = allowed / "sneaky"
        link.symlink_to(outside.parent, target_is_directory=True)
        with pytest.raises(EngForbiddenError):
            store.register_repo("u1", str(link / "repo"))
        # a root outside the allowlist entirely
        with pytest.raises(EngForbiddenError):
            store.register_repo("u1", str(outside))
    finally:
        store.close()


def test_register_repo_rejects_nongit_missing_sensitive(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    store = PatchStore(tmp_path / "eng.sqlite3", allowed_roots=[allowed])
    try:
        # non-git directory inside an allowed root
        plain = allowed / "plain"
        plain.mkdir()
        (plain / "a.txt").write_text("x")
        with pytest.raises(EngStateError):
            store.register_repo("u1", str(plain))
        # missing path
        with pytest.raises(EngStateError):
            store.register_repo("u1", str(allowed / "nope"))
        # a file, not a directory
        f = allowed / "f.txt"
        f.write_text("x")
        with pytest.raises(EngStateError):
            store.register_repo("u1", str(f))
    finally:
        store.close()
    # sensitive locations refused even under a permissive allowlist
    wide = PatchStore(tmp_path / "eng2.sqlite3", allowed_roots=["/"])
    try:
        with pytest.raises(EngForbiddenError):
            wide.register_repo("u1", "/etc")
        with pytest.raises(EngForbiddenError):
            wide.register_repo("u1", str(Path.home()))
        with pytest.raises(EngForbiddenError):
            wide.register_repo("u1", str(Path.home() / ".ssh"))
    finally:
        wide.close()


def test_register_repo_empty_allowlist_denies_all(tmp_path, git_repo):
    store = PatchStore(tmp_path / "eng.sqlite3")  # no allowed_roots
    try:
        with pytest.raises(EngForbiddenError):
            store.register_repo("u1", str(git_repo))
    finally:
        store.close()


def test_patch_private_by_default_workspace_boundary(store, git_repo):
    """workspace_id=None → owner+admin only; binding requires membership."""
    repo = store.register_repo("u1", str(git_repo))
    priv = _mk_patch(store, repo, workspace_id=None)
    assert priv["workspace_id"] is None
    # creator sees it; anyone else gets 404 even with workspace ids
    assert store.get_patch(priv["id"], "u1")["id"] == priv["id"]
    with pytest.raises(EngNotFoundError):
        store.get_patch(priv["id"], "u2", workspace_ids=_WS)
    with pytest.raises(EngNotFoundError):
        store.get_patch(priv["id"], "u2", is_admin=False,
                        workspace_ids={"ws-eng"})
    # admin still sees everything
    assert store.get_patch(priv["id"], "admin", is_admin=True)["id"] \
        == priv["id"]
    # creator cannot bind to a workspace they don't belong to
    with pytest.raises(EngForbiddenError):
        store.create_patch(
            "u1", repo["id"], files_changed=["hello.py"],
            diff=_real_diff(git_repo), workspace_id="ws-other",
            workspace_ids=_WS)
    # …but can bind to their own
    shared = _mk_patch(store, repo, workspace_id="ws-eng")
    assert store.get_patch(shared["id"], "u2",
                           workspace_ids=_WS)["id"] == shared["id"]


def test_analyze_repo_non_git_and_missing(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.txt").write_text("x")
    res = repo_intel.analyze_repo(plain)
    assert res["is_git"] is False and res["head_commit"] is None
    assert repo_intel.analyze_repo(tmp_path / "nope")["error"]
    f = tmp_path / "a.txt"
    f.write_text("x")
    assert repo_intel.analyze_repo(f)["error"]   # file, not a directory


def test_intel_cache_ttl(git_repo):
    cache = repo_intel.IntelCache(ttl_s=60)
    r1, m1 = cache.get(git_repo)
    r2, m2 = cache.get(git_repo)
    assert m1["cached"] is False and m2["cached"] is True
    assert r1["head_commit"] == r2["head_commit"]
    r3, m3 = cache.get(git_repo, refresh=True)
    assert m3["cached"] is False
    cache.clear()


# ------------------------------------------------------------- patch store

def test_repo_registry_and_patch_create(store, git_repo):
    repo = store.register_repo("u1", str(git_repo), name="demo")
    assert repo["is_git"] == 1 and repo["head_commit"]
    patch = _mk_patch(store, repo)
    assert patch["state"] == "proposed"
    assert patch["apply_state"] == "none"
    assert patch["base_commit"] == repo["head_commit"]
    assert patch["workspace_id"] == "ws-eng"
    # patches are workspace-readable (review needs non-creator visibility)…
    assert store.get_patch(patch["id"], "u2", workspace_ids=_WS)["id"] \
        == patch["id"]
    # …but NOT to users outside the bound workspace
    with pytest.raises(EngNotFoundError):
        store.get_patch(patch["id"], "u3")
    with pytest.raises(EngNotFoundError):
        store.get_patch(patch["id"], "u3", workspace_ids={"other-ws"})
    assert store.list_patches("u3") == []
    assert {p["id"] for p in store.list_patches("u2", workspace_ids=_WS)} \
        == {patch["id"]}
    # …and the repo registration stays owner-scoped
    with pytest.raises(EngNotFoundError):
        store.get_repo(repo["id"], "u2")
    # duplicate path registration rejected
    with pytest.raises(EngStateError):
        store.register_repo("u2", str(git_repo))


def test_patch_lifecycle_and_separation(store, git_repo):
    patch = _mk_patch(store, git_repo)
    # creator cannot self-review (owner can see own patch; SoD still 403)
    store.submit_for_review(patch["id"], "u1")
    with pytest.raises(EngForbiddenError):
        store.decide_review(patch["id"], "u1", True)
    # a workspace member who cannot see the patch cannot review it either
    with pytest.raises(EngNotFoundError):
        store.decide_review(patch["id"], "u3", True, workspace_ids=set())
    store.decide_review(patch["id"], "u2", True, note="lgtm",
                        workspace_ids=_WS)
    p = store.get_patch(patch["id"], "u1")
    assert p["state"] == "approved" and p["reviewed_by"] == "u2"
    # approved patch can be withdrawn? no — only proposed/in_review
    with pytest.raises(EngStateError):
        store.withdraw(patch["id"], "u1")


def test_patch_reject_and_withdraw(store, git_repo):
    repo = store.register_repo("u1", str(git_repo))
    p1 = _mk_patch(store, repo)
    store.submit_for_review(p1["id"], "u1")
    store.decide_review(p1["id"], "u2", False, note="bad diff",
                        workspace_ids=_WS)
    assert store.get_patch(p1["id"], "u1")["state"] == "rejected"
    p2 = _mk_patch(store, repo)
    store.withdraw(p2["id"], "u1")
    assert store.get_patch(p2["id"], "u1")["state"] == "withdrawn"
    # apply on non-approved patch refused
    with pytest.raises(EngStateError):
        store.request_apply(p2["id"], "u1", approvals=None,
                            v4_principal=_v4p("u1"))


def test_apply_requires_approval(store, git_repo, approvals):
    patch = _mk_patch(store, git_repo)
    _approve_patch(store, patch, approvals)
    # apply without request_apply → error
    with pytest.raises(EngApplyError):
        store.apply(patch["id"], "u1", approvals=approvals,
                    v4_principal=_v4p("u1"))
    out = store.request_apply(patch["id"], "u1", approvals=approvals,
                              v4_principal=_v4p("u1"))
    assert out["apply_state"] == "pending_approval"
    assert out["apply_approval_id"].startswith("apr_")
    # approval still pending → apply refused
    with pytest.raises(EngApplyError):
        store.apply(patch["id"], "u1", approvals=approvals,
                    v4_principal=_v4p("u1"))
    # approve the v4 approval — unassigned approvals are only visible to
    # the requester or an admin, so the decider is an admin principal
    approvals.decide(_v4p("admin1", admin=True), out["apply_approval_id"],
                     "approve")
    # now apply executes git apply for real
    res = store.apply(patch["id"], "u1", approvals=approvals,
                      v4_principal=_v4p("u1"))
    assert res["apply_state"] == "applied"
    assert 'print("hello")' in (git_repo / "hello.py").read_text()
    # idempotent-ish: second apply refused
    with pytest.raises(EngStateError):
        store.apply(patch["id"], "u1", approvals=approvals,
                    v4_principal=_v4p("u1"))


def test_apply_blocked_when_base_moved(store, git_repo, approvals):
    patch = _mk_patch(store, git_repo)
    _approve_patch(store, patch, approvals)
    out = store.request_apply(patch["id"], "u1", approvals=approvals,
                              v4_principal=_v4p("u1"))
    approvals.decide(_v4p("admin1", admin=True), out["apply_approval_id"],
                     "approve")
    # move HEAD
    (git_repo / "other.txt").write_text("x")
    _git(git_repo, "add", "-A")
    _git(git_repo, "commit", "-qm", "move")
    with pytest.raises(EngApplyError, match="base_commit moved"):
        store.apply(patch["id"], "u1", approvals=approvals,
                    v4_principal=_v4p("u1"))
    assert store.get_patch(patch["id"], "u1")["apply_state"] == "failed"


def test_apply_denied_approval_blocks(store, git_repo, approvals):
    patch = _mk_patch(store, git_repo)
    _approve_patch(store, patch, approvals)
    out = store.request_apply(patch["id"], "u1", approvals=approvals,
                              v4_principal=_v4p("u1"))
    approvals.decide(_v4p("admin1", admin=True), out["apply_approval_id"],
                     "deny")
    with pytest.raises(EngApplyError):
        store.apply(patch["id"], "u1", approvals=approvals,
                    v4_principal=_v4p("u1"))
    # file untouched
    assert 'print("hi")' in (git_repo / "hello.py").read_text()


# ------------------------------------------------------------- HTTP surface

def _eng_settings(tmp_path: Path, enabled: bool):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": {"eng_workspace_v1": enabled,
                  "eng": {"allowed_roots": [str(tmp_path)]}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _eng_client(tmp_path, enabled=True):
    app = create_app(_eng_settings(tmp_path, enabled),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def test_http_flag_off_404(tmp_path):
    with _eng_client(tmp_path, enabled=False) as c:
        u = register(c, "engoff")
        assert u.req("GET", "/api/v5/eng/repos").status_code == 404
        assert u.req("GET", "/api/v5/eng/patches").status_code == 404


def test_http_end_to_end(tmp_path, git_repo):
    with _eng_client(tmp_path, enabled=True) as c:
        # first user bootstraps as admin; second is a plain member
        admin = register(c, "engadmin")
        member = register(c, "engmember")
        assert admin.data["is_admin"] is True

        r = member.req("POST", "/api/v5/eng/repos",
                       json={"path": str(git_repo), "name": "demo"})
        assert r.status_code == 201, r.text
        repo_id = r.json()["repo"]["id"]

        r = member.req("GET", f"/api/v5/eng/repos/{repo_id}/intel")
        assert r.status_code == 200, r.text
        intel = r.json()["intel"]
        assert intel["is_git"] and intel["head_commit"]
        assert intel["language_stats"]["python"]["files"] == 1
        # cached second call
        r2 = member.req("GET", f"/api/v5/eng/repos/{repo_id}/intel")
        assert r2.json()["cache"]["cached"] is True

        diff = _real_diff(git_repo)
        r = member.req("POST", f"/api/v5/eng/repos/{repo_id}/patches",
                       json={"files_changed": ["hello.py"], "diff": diff,
                             "rationale": "better greeting",
                             "verification_plan": ["run hello.py"]})
        assert r.status_code == 201, r.text
        patch = r.json()["patch"]
        pid = patch["id"]
        assert patch["state"] == "proposed" and patch["apply_state"] == "none"
        # tenant boundary: the patch is private (no workspace_id) — the
        # owner reads it, other users get 404 and never see it in lists
        other = register(c, "engother")
        assert other.req("GET", f"/api/v5/eng/patches/{pid}").status_code == 404
        r = other.req("GET", "/api/v5/eng/patches")
        assert all(i["id"] != pid for i in r.json()["items"])
        r = member.req("GET", f"/api/v5/eng/patches/{pid}")
        assert r.status_code == 200
        # …and a non-member cannot review what it cannot see
        assert other.req("POST", f"/api/v5/eng/patches/{pid}/review",
                         json={"decision": "approve"}).status_code == 404

        # member cannot self-review
        member.req("POST", f"/api/v5/eng/patches/{pid}/submit")
        r = member.req("POST", f"/api/v5/eng/patches/{pid}/review",
                       json={"decision": "approve"})
        assert r.status_code == 403
        r = admin.req("POST", f"/api/v5/eng/patches/{pid}/review",
                      json={"decision": "approve", "note": "ok"})
        assert r.status_code == 200, r.text
        assert r.json()["patch"]["state"] == "approved"

        # request apply → pending approval; apply blocked meanwhile
        r = member.req("POST", f"/api/v5/eng/patches/{pid}/request-apply")
        assert r.status_code == 200, r.text
        patch = r.json()["patch"]
        assert patch["apply_state"] == "pending_approval"
        aid = patch["apply_approval_id"]
        r = member.req("POST", f"/api/v5/eng/patches/{pid}/apply")
        assert r.status_code == 409

        # admin sees + approves the v4 approval
        r = admin.req("GET", f"/api/v5/eng/approvals/{aid}")
        assert r.status_code == 200, r.text
        assert r.json()["approval"]["action_type"] == APPLY_ACTION_TYPE
        r = admin.req("POST", f"/api/v5/eng/approvals/{aid}/decide",
                      json={"decision": "approve"})
        assert r.status_code == 200, r.text
        assert r.json()["approval"]["status"] == "approved"

        # member (creator) applies — approval bound to exact payload
        r = member.req("POST", f"/api/v5/eng/patches/{pid}/apply")
        assert r.status_code == 200, r.text
        assert r.json()["patch"]["apply_state"] == "applied"
        assert 'print("hello")' in (git_repo / "hello.py").read_text()

        # member cannot see admin's repos; admin sees member's? no —
        # repos are owner-scoped; admin flag gives tenant-wide read
        r = admin.req("GET", "/api/v5/eng/repos")
        assert any(i["id"] == repo_id for i in r.json()["items"])
