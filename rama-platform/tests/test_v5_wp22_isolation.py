"""WP-22 isolation tests — V5 eng isolated execution (``v5.eng_isolated_exec``).

Covers:
- ``worktrees`` — scrubbed git env, worktree add/remove, porcelain path
  parsing, orphan reaper.
- ``PatchStore`` isolated mode — ``apply`` runs inside a detached
  ``git worktree`` at ``base_commit``: the registered repo's working
  tree is NEVER touched; changed paths are audited against
  ``files_changed``; the verified tree hash (``git write-tree``) is
  recorded; promotion is a separate ``eng.patch.promote`` approval bound
  to that hash.
- Guards — tampered diff (sha mismatch), undeclared paths, moved base.
- Cleanup — worktree removed on promote, TTL/orphan reaper.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.eng import worktrees
from rama_server.v5.eng.patches import (
    PROMOTE_ACTION_TYPE, EngApplyError, EngStateError, PatchStore,
    diff_sha256,
)
from rama_server.v4.missions.approvals import ApprovalService
from rama_server.v4.missions._common import Principal as V4Principal

from conftest import register

_GIT = shutil.which("git") or "git"
_WS = {"ws-eng"}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run([_GIT, "-C", str(repo), *args],
                          capture_output=True, text=True, check=True)
    return proc.stdout.strip()


@pytest.fixture
def git_repo(tmp_path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    (repo / "hello.py").write_text(
        'def main():\n    print("hi")\n\n\nif __name__ == "__main__":\n'
        '    main()\n')
    (repo / "index.js").write_text("console.log('x');\n")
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
def iso_store(tmp_path):
    """PatchStore with isolated execution ON (flag-equivalent)."""
    s = PatchStore(tmp_path / "v5_eng.sqlite3",
                   allowed_roots=[tmp_path],
                   isolated_exec=True,
                   isolation_root=tmp_path / "iso")
    yield s
    s.close()


@pytest.fixture
def direct_store(tmp_path):
    """PatchStore with isolation OFF — pre-WP-22 direct apply."""
    s = PatchStore(tmp_path / "v5_eng.sqlite3", allowed_roots=[tmp_path])
    yield s
    s.close()


def _real_diff(repo_path: Path, rel: str = "hello.py",
               old: str = 'print("hi")', new: str = 'print("hello")'
               ) -> str:
    target = repo_path / rel
    orig = target.read_text()
    assert old in orig
    target.write_text(orig.replace(old, new))
    diff = subprocess.run([_GIT, "-C", str(repo_path), "diff"],
                          capture_output=True, text=True,
                          check=True).stdout
    target.write_text(orig)
    assert diff.strip()
    return diff


def _mk_patch(store: PatchStore, repo, owner="u1",
              files=None, diff=None) -> dict:
    repo_row = repo if isinstance(repo, dict) else \
        store.register_repo(owner, str(repo))
    return store.create_patch(
        owner, repo_row["id"],
        files_changed=files or ["hello.py"],
        diff=diff if diff is not None else _real_diff(Path(repo_row["path"])),
        rationale="improve greeting", verification_plan=["run hello.py"],
        workspace_id="ws-eng", workspace_ids=_WS, is_admin=False)


def _approve(store, patch, approvals, reviewer="u2"):
    store.submit_for_review(patch["id"], patch["created_by"])
    store.decide_review(patch["id"], reviewer, True, is_admin=False,
                        workspace_ids=_WS)


def _grant_apply(store, patch, approvals):
    out = store.request_apply(patch["id"], "u1", approvals=approvals,
                              v4_principal=_v4p("u1"))
    approvals.decide(_v4p("admin1", admin=True),
                     out["apply_approval_id"], "approve")
    return out


def _to_verified(store, patch, approvals):
    """Drive a patch to apply_state='verified' (isolated apply done)."""
    _approve(store, patch, approvals)
    _grant_apply(store, patch, approvals)
    return store.apply(patch["id"], "u1", approvals=approvals,
                       v4_principal=_v4p("u1"))


def _grant_promote(store, patch, approvals):
    out = store.request_promote(patch["id"], "u1", approvals=approvals,
                                v4_principal=_v4p("u1"))
    approvals.decide(_v4p("admin1", admin=True),
                     out["promote_approval_id"], "approve")
    return out


# ------------------------------------------------------------- worktrees

def test_git_env_is_scrubbed(monkeypatch):
    monkeypatch.setenv("RAMA_TEST_SECRET", "sekret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    env = worktrees.git_env(home="/tmp/ramahome")
    for leaked in ("RAMA_TEST_SECRET", "AWS_SECRET_ACCESS_KEY",
                   "OPENAI_API_KEY"):
        assert leaked not in env
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["GIT_ASKPASS"] == "/bin/false"
    assert env["HOME"] == "/tmp/ramahome"
    assert "PATH" in env


def test_porcelain_paths_parse():
    out = " M hello.py\n?? new_file.txt\nR  old.py -> new.py\n"
    paths = worktrees.porcelain_paths(out)
    assert paths == {"hello.py", "new_file.txt", "old.py", "new.py"}


def test_worktree_add_remove_and_orphan_reaper(git_repo, tmp_path):
    mgr = worktrees.WorktreeManager(tmp_path / "iso")
    head = _git(git_repo, "rev-parse", "HEAD")
    wt = mgr.add(git_repo, "patch_test1", head)
    assert wt.is_dir() and wt.is_relative_to(mgr.iso_root)
    # the worktree is a real checkout at base_commit
    assert _git(wt, "rev-parse", "HEAD") == head
    # path escape refused
    with pytest.raises(worktrees.WorktreeError):
        mgr.path_for("../escape")
    # orphan reaper removes it (not in live set)
    removed = mgr.reap_orphans(git_repo, set())
    assert str(wt.resolve()) in removed
    assert not wt.exists()
    # live path is kept
    wt2 = mgr.add(git_repo, "patch_test2", head)
    kept = mgr.reap_orphans(git_repo, {str(wt2.resolve())})
    assert kept == [] and wt2.exists()
    mgr.remove(git_repo, wt2)
    assert not wt2.exists()


def test_remove_refuses_absolute_path_outside_isolation_root(
        git_repo, tmp_path):
    """MA-1: ``remove`` must verify resolve+containment BEFORE any git/fs
    op — an absolute path outside ``iso_root`` raises ``WorktreeError``
    and the directory is left completely untouched (no ``rmtree``
    fallback)."""
    mgr = worktrees.WorktreeManager(tmp_path / "iso")
    outside = tmp_path / "outside_wt"
    outside.mkdir()
    (outside / "keep.txt").write_text("precious")
    # even when the foreign dir looks like a git worktree target
    with pytest.raises(worktrees.WorktreeError,
                       match="escapes isolation root"):
        mgr.remove(git_repo, outside)
    assert outside.is_dir()
    assert (outside / "keep.txt").read_text() == "precious"
    # the isolation root itself is refused too — the rmtree fallback
    # must never be able to delete it
    with pytest.raises(worktrees.WorktreeError):
        mgr.remove(git_repo, mgr.iso_root)
    assert (mgr.iso_root / ".git-home").is_dir()


# ------------------------------------------------- isolated apply / verify

def test_isolated_apply_verifies_and_leaves_repo_untouched(
        iso_store, git_repo, approvals, tmp_path):
    patch = _mk_patch(iso_store, git_repo)
    out = _to_verified(iso_store, patch, approvals)
    assert out["apply_state"] == "verified"
    res = out["apply_result"]
    assert res["ok"] and res["stage"] == "verified"
    assert res["exec_mode"] == "isolated"
    assert res["verified_tree"] and len(res["verified_tree"]) == 40
    assert res["changed_paths"] == ["hello.py"]
    # registered repo working tree is UNTOUCHED
    assert 'print("hi")' in (git_repo / "hello.py").read_text()
    assert " M " not in _git(git_repo, "status", "--porcelain")
    # the scratch worktree exists under the isolation root and carries
    # the change
    wt = Path(res["worktree_path"])
    assert wt.is_dir()
    assert wt.is_relative_to(tmp_path / "iso")
    assert 'print("hello")' in (wt / "hello.py").read_text()
    # persisted columns
    row = iso_store.get_patch(patch["id"], "u1")
    assert row["exec_mode"] == "isolated"
    assert row["verified_tree"] == res["verified_tree"]
    assert row["worktree_path"] == str(wt)


def test_isolated_apply_rejects_undeclared_paths(
        iso_store, git_repo, approvals):
    """A diff touching files outside ``files_changed`` fails verification
    even though ``git apply`` itself would succeed."""
    repo = iso_store.register_repo("u1", str(git_repo))
    # craft a diff modifying BOTH hello.py and index.js
    h = git_repo / "hello.py"
    j = git_repo / "index.js"
    oh, oj = h.read_text(), j.read_text()
    h.write_text(oh.replace('print("hi")', 'print("hello")'))
    j.write_text(oj.replace("console.log('x')", "console.log('y')"))
    diff = subprocess.run([_GIT, "-C", str(git_repo), "diff"],
                          capture_output=True, text=True,
                          check=True).stdout
    h.write_text(oh)
    j.write_text(oj)
    patch = iso_store.create_patch(
        "u1", repo["id"], files_changed=["hello.py"], diff=diff,
        workspace_id="ws-eng", workspace_ids=_WS)
    _approve(iso_store, patch, approvals)
    _grant_apply(iso_store, patch, approvals)
    with pytest.raises(EngApplyError, match="undeclared paths"):
        iso_store.apply(patch["id"], "u1", approvals=approvals,
                        v4_principal=_v4p("u1"))
    row = iso_store.get_patch(patch["id"], "u1")
    assert row["apply_state"] == "failed"
    assert row["worktree_path"] is None      # cleaned up on verify fail
    assert 'print("hi")' in (git_repo / "hello.py").read_text()
    assert "console.log('x')" in (git_repo / "index.js").read_text()


def test_isolated_apply_rejects_tampered_diff(
        iso_store, git_repo, approvals):
    """Post-approval tampering of the stored diff is caught by the
    diff_sha256 integrity re-check before any git runs."""
    patch = _mk_patch(iso_store, git_repo)
    _approve(iso_store, patch, approvals)
    _grant_apply(iso_store, patch, approvals)
    # tamper: swap the payload bytes; diff_sha256 column unchanged so the
    # approval payload hash still matches — the integrity guard must fire
    tampered = patch["diff"].replace('print("hello")', 'print("PWNED")')
    assert tampered != patch["diff"]
    iso_store.conn.execute(
        "UPDATE eng_patches SET diff=? WHERE id=?",
        (tampered, patch["id"]))
    iso_store.conn.commit()
    with pytest.raises(EngApplyError, match="diff_sha256"):
        iso_store.apply(patch["id"], "u1", approvals=approvals,
                        v4_principal=_v4p("u1"))
    row = iso_store.get_patch(patch["id"], "u1")
    assert row["apply_state"] == "failed"
    assert 'print("hi")' in (git_repo / "hello.py").read_text()


def test_isolated_apply_refused_when_base_moved(
        iso_store, git_repo, approvals):
    patch = _mk_patch(iso_store, git_repo)
    _approve(iso_store, patch, approvals)
    _grant_apply(iso_store, patch, approvals)
    (git_repo / "other.txt").write_text("x")
    _git(git_repo, "add", "-A")
    _git(git_repo, "commit", "-qm", "move")
    with pytest.raises(EngApplyError, match="base_commit moved"):
        iso_store.apply(patch["id"], "u1", approvals=approvals,
                        v4_principal=_v4p("u1"))
    row = iso_store.get_patch(patch["id"], "u1")
    assert row["apply_state"] == "failed"
    assert row["worktree_path"] is None


def test_isolated_apply_still_requires_apply_approval(
        iso_store, git_repo, approvals):
    patch = _mk_patch(iso_store, git_repo)
    _approve(iso_store, patch, approvals)
    with pytest.raises(EngApplyError):
        iso_store.apply(patch["id"], "u1", approvals=approvals,
                        v4_principal=_v4p("u1"))
    # and repo untouched
    assert 'print("hi")' in (git_repo / "hello.py").read_text()


# ---------------------------------------------------------------- promote

def test_promote_requires_second_approval_bound_to_tree(
        iso_store, git_repo, approvals):
    patch = _mk_patch(iso_store, git_repo)
    out = _to_verified(iso_store, patch, approvals)
    verified_tree = out["apply_result"]["verified_tree"]

    # promote before request_promote → refused
    with pytest.raises(EngApplyError, match="request_promote"):
        iso_store.promote(patch["id"], "u1", approvals=approvals,
                          v4_principal=_v4p("u1"))

    pout = iso_store.request_promote(patch["id"], "u1",
                                     approvals=approvals,
                                     v4_principal=_v4p("u1"))
    assert pout["apply_state"] == "promote_pending"
    payload = pout["promote_payload"]
    assert payload["verified_tree"] == verified_tree
    assert payload["patch_id"] == patch["id"]
    # approval still pending → promote refused, repo still untouched
    with pytest.raises(EngApplyError):
        iso_store.promote(patch["id"], "u1", approvals=approvals,
                          v4_principal=_v4p("u1"))
    assert 'print("hi")' in (git_repo / "hello.py").read_text()

    approvals.decide(_v4p("admin1", admin=True),
                     pout["promote_approval_id"], "approve")
    res = iso_store.promote(patch["id"], "u1", approvals=approvals,
                            v4_principal=_v4p("u1"))
    assert res["apply_state"] == "applied"
    assert res["apply_result"]["promoted_from_verified_tree"] \
        == verified_tree
    # NOW the real repo carries the change
    assert 'print("hello")' in (git_repo / "hello.py").read_text()
    # worktree released
    assert res["worktree_path"] is None
    iso_root = Path(iso_store._worktrees.iso_root)
    leftovers = [p for p in iso_root.iterdir() if p.name != ".git-home"]
    assert leftovers == []


def test_promote_blocked_when_base_moved_after_verify(
        iso_store, git_repo, approvals):
    patch = _mk_patch(iso_store, git_repo)
    _to_verified(iso_store, patch, approvals)
    _grant_promote(iso_store, patch, approvals)
    # HEAD moves between verify and promote → refused
    (git_repo / "other.txt").write_text("x")
    _git(git_repo, "add", "-A")
    _git(git_repo, "commit", "-qm", "move")
    with pytest.raises(EngApplyError, match="base_commit moved"):
        iso_store.promote(patch["id"], "u1", approvals=approvals,
                          v4_principal=_v4p("u1"))
    assert 'print("hi")' in (git_repo / "hello.py").read_text()


def test_request_promote_only_from_verified(iso_store, git_repo,
                                            approvals):
    patch = _mk_patch(iso_store, git_repo)
    _approve(iso_store, patch, approvals)
    # approved but never applied → no verified result
    with pytest.raises(EngStateError, match="verified"):
        iso_store.request_promote(patch["id"], "u1", approvals=approvals,
                                  v4_principal=_v4p("u1"))
    # direct-mode patch can never reach verified → promote impossible
    # (apply_state 'applied' via direct path is covered by WP-22 tests)


# ---------------------------------------------------------------- reaper

def test_reaper_removes_failed_promo_worktree_after_ttl(
        iso_store, git_repo, approvals):
    patch = _mk_patch(iso_store, git_repo)
    _to_verified(iso_store, patch, approvals)
    _grant_promote(iso_store, patch, approvals)
    # promote fails (injected runner) → failed, worktree retained
    with pytest.raises(EngApplyError):
        iso_store.promote(
            patch["id"], "u1", approvals=approvals,
            v4_principal=_v4p("u1"),
            runner=lambda *a, **k: {"ok": False, "stage": "apply",
                                    "error": "boom"})
    row = iso_store.get_patch(patch["id"], "u1")
    assert row["apply_state"] == "failed"
    wt = row["worktree_path"]
    assert wt and Path(wt).exists()
    # within TTL the worktree is kept for forensics
    res = iso_store.reap_worktrees(ttl_s=3600)
    assert wt in res["kept"] and Path(wt).exists()
    # past TTL it is reaped
    res = iso_store.reap_worktrees(ttl_s=0)
    assert wt in res["removed"]
    assert not Path(wt).exists()
    assert iso_store.get_patch(patch["id"], "u1")["worktree_path"] is None


def test_reaper_sweeps_orphan_worktrees(iso_store, git_repo, approvals):
    iso_store.register_repo("u1", str(git_repo))   # sweep is per-repo
    mgr = iso_store._worktrees
    head = _git(git_repo, "rev-parse", "HEAD")
    orphan = mgr.add(git_repo, "patch_orphan", head)
    res = iso_store.reap_worktrees()
    assert str(orphan.resolve()) in res["removed"]
    assert not orphan.exists()


def test_verified_worktree_survives_reaper(iso_store, git_repo,
                                           approvals):
    patch = _mk_patch(iso_store, git_repo)
    out = _to_verified(iso_store, patch, approvals)
    wt = out["apply_result"]["worktree_path"]
    res = iso_store.reap_worktrees(ttl_s=0)
    assert wt in res["kept"] and Path(wt).exists()


# ------------------------------------------------- flag-off / direct mode

def test_direct_mode_unchanged_when_isolation_off(
        direct_store, git_repo, approvals):
    patch = _mk_patch(direct_store, git_repo)
    _approve(direct_store, patch, approvals)
    _grant_apply(direct_store, patch, approvals)
    res = direct_store.apply(patch["id"], "u1", approvals=approvals,
                             v4_principal=_v4p("u1"))
    assert res["apply_state"] == "applied"     # direct, no verified step
    row = direct_store.get_patch(patch["id"], "u1")
    assert row["exec_mode"] is None
    assert 'print("hello")' in (git_repo / "hello.py").read_text()
    # promote is not reachable from the direct path
    with pytest.raises(EngStateError):
        direct_store.request_promote(patch["id"], "u1",
                                     approvals=approvals,
                                     v4_principal=_v4p("u1"))


# ----------------------------------------------------------------- HTTP e2e

def _iso_settings(tmp_path: Path, isolated: bool):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1",
                                        "localhost"]},
           "v5": {"eng_workspace_v1": True,
                  "eng_isolated_exec_v1": isolated,
                  "eng": {"allowed_roots": [str(tmp_path)]}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _iso_client(tmp_path, isolated=True):
    app = create_app(_iso_settings(tmp_path, isolated),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def test_http_isolated_end_to_end(tmp_path, git_repo):
    with _iso_client(tmp_path, isolated=True) as c:
        admin = register(c, "isoadmin")
        member = register(c, "isomember")
        assert admin.data["is_admin"] is True

        r = member.req("POST", "/api/v5/eng/repos",
                       json={"path": str(git_repo), "name": "demo"})
        assert r.status_code == 201, r.text
        repo_id = r.json()["repo"]["id"]

        diff = _real_diff(git_repo)
        r = member.req("POST", f"/api/v5/eng/repos/{repo_id}/patches",
                       json={"files_changed": ["hello.py"], "diff": diff})
        assert r.status_code == 201, r.text
        pid = r.json()["patch"]["id"]

        member.req("POST", f"/api/v5/eng/patches/{pid}/submit")
        # patch is private → only admin can review
        r = admin.req("POST", f"/api/v5/eng/patches/{pid}/review",
                      json={"decision": "approve"})
        assert r.status_code == 200, r.text

        r = member.req("POST", f"/api/v5/eng/patches/{pid}/request-apply")
        assert r.status_code == 200, r.text
        apply_appr = r.json()["patch"]["apply_approval_id"]
        r = admin.req("POST", f"/api/v5/eng/approvals/{apply_appr}/decide",
                      json={"decision": "approve"})
        assert r.status_code == 200, r.text

        r = member.req("POST", f"/api/v5/eng/patches/{pid}/apply")
        assert r.status_code == 200, r.text
        patch = r.json()["patch"]
        assert patch["apply_state"] == "verified"   # NOT applied
        assert 'print("hi")' in (git_repo / "hello.py").read_text()
        iso_root = tmp_path / "data" / "v5_eng_isolation"
        assert iso_root.is_dir() and any(
            p.name.startswith("patch_") for p in iso_root.iterdir())

        r = member.req("POST",
                       f"/api/v5/eng/patches/{pid}/request-promote")
        assert r.status_code == 200, r.text
        promote_appr = r.json()["patch"]["promote_approval_id"]
        r = admin.req("POST",
                      f"/api/v5/eng/approvals/{promote_appr}/decide",
                      json={"decision": "approve"})
        assert r.status_code == 200, r.text

        r = member.req("POST", f"/api/v5/eng/patches/{pid}/promote")
        assert r.status_code == 200, r.text
        assert r.json()["patch"]["apply_state"] == "applied"
        assert 'print("hello")' in (git_repo / "hello.py").read_text()
        # worktree released
        leftovers = [p for p in iso_root.iterdir() if p.name != ".git-home"]
        assert leftovers == []


def test_http_flag_off_direct_apply_unchanged(tmp_path, git_repo):
    with _iso_client(tmp_path, isolated=False) as c:
        admin = register(c, "dadmin")
        member = register(c, "dmember")
        r = member.req("POST", "/api/v5/eng/repos",
                       json={"path": str(git_repo)})
        repo_id = r.json()["repo"]["id"]
        diff = _real_diff(git_repo)
        r = member.req("POST", f"/api/v5/eng/repos/{repo_id}/patches",
                       json={"files_changed": ["hello.py"], "diff": diff})
        pid = r.json()["patch"]["id"]
        member.req("POST", f"/api/v5/eng/patches/{pid}/submit")
        admin.req("POST", f"/api/v5/eng/patches/{pid}/review",
                  json={"decision": "approve"})
        r = member.req("POST",
                       f"/api/v5/eng/patches/{pid}/request-apply")
        admin.req("POST",
                  f"/api/v5/eng/approvals/"
                  f"{r.json()['patch']['apply_approval_id']}/decide",
                  json={"decision": "approve"})
        r = member.req("POST", f"/api/v5/eng/patches/{pid}/apply")
        assert r.json()["patch"]["apply_state"] == "applied"
        assert 'print("hello")' in (git_repo / "hello.py").read_text()
        # promote surface exists but refuses (no verified result)
        r = member.req("POST",
                       f"/api/v5/eng/patches/{pid}/request-promote")
        assert r.status_code == 409
