"""TestRunnerGateway tests — bounded allowlisted verification commands.

Covers:
- command/arg allowlist rejection (arbitrary commands, path escapes,
  shell-metachar args),
- per-command timeout + output byte caps (bounded artifacts),
- evidence manifest fields (argv/cwd/exit code/duration/artifact
  sha256, patch_id + diff_sha256 + base_commit binding),
- execution cwd policy (repo root direct mode; isolated worktree when
  present),
- authz gating (creator-or-admin; approved+testable apply_state only),
- HTTP surface: flag-off 404, end-to-end run-tests.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.eng.patches import (
    EngForbiddenError, EngStateError, PatchStore,
)
from rama_server.v5.eng.test_runner import (
    CatalogEntry, TestRunnerGateway, catalog_from_config,
)
from rama_server.v4.missions.approvals import ApprovalService
from rama_server.v4.missions._common import Principal as V4Principal

from conftest import register

_GIT = shutil.which("git") or "git"
_PY = sys.executable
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


@pytest.fixture
def iso_store(tmp_path):
    s = PatchStore(tmp_path / "v5_eng.sqlite3",
                   allowed_roots=[tmp_path],
                   isolated_exec=True,
                   isolation_root=tmp_path / "iso")
    yield s
    s.close()


def _real_diff(repo_path: Path) -> str:
    target = repo_path / "hello.py"
    orig = target.read_text()
    target.write_text(orig.replace('print("hi")', 'print("hello")'))
    diff = subprocess.run([_GIT, "-C", str(repo_path), "diff"],
                          capture_output=True, text=True,
                          check=True).stdout
    target.write_text(orig)
    assert diff.strip()
    return diff


def _mk_patch(store: PatchStore, repo, owner="u1") -> dict:
    repo_row = repo if isinstance(repo, dict) else \
        store.register_repo(owner, str(repo))
    return store.create_patch(
        owner, repo_row["id"], files_changed=["hello.py"],
        diff=_real_diff(Path(repo_row["path"])),
        rationale="improve greeting", verification_plan=["pytest"],
        workspace_id="ws-eng", workspace_ids=_WS, is_admin=False)


def _approve(store, patch, approvals):
    store.submit_for_review(patch["id"], patch["created_by"])
    store.decide_review(patch["id"], "u2", True, is_admin=False,
                        workspace_ids=_WS)


def _apply(store, patch, approvals):
    """Full approval-gated apply → apply_state 'applied' (direct) or
    'verified' (isolated)."""
    _approve(store, patch, approvals)
    out = store.request_apply(patch["id"], "u1", approvals=approvals,
                              v4_principal=_v4p("u1"))
    approvals.decide(_v4p("admin1", admin=True),
                     out["apply_approval_id"], "approve")
    return store.apply(patch["id"], "u1", approvals=approvals,
                       v4_principal=_v4p("u1"))


# ---------------------------------------------------------------- catalog

_TEST_CATALOG = {
    "ok": CatalogEntry("ok", (_PY, "-c", "print('runner-ok')"),
                       timeout_s=10),
    "fail": CatalogEntry("fail", (_PY, "-c",
                                  "import sys; print('bad');"
                                  "sys.exit(3)"), timeout_s=10),
    "slow": CatalogEntry("slow", (_PY, "-c",
                                  "import time; time.sleep(30)"),
                         timeout_s=1),
    "big": CatalogEntry("big", (_PY, "-c", "print('x' * 200000)"),
                        timeout_s=10, max_output_bytes=1024),
    "envcheck": CatalogEntry("envcheck", (_PY, "-c",
                                          "import os;"
                                          "print('SECRET' in str(os.environ))"),
                             timeout_s=10),
}


def _gateway(store: PatchStore, tmp_path: Path,
             catalog=None) -> TestRunnerGateway:
    return TestRunnerGateway(store, catalog=catalog or _TEST_CATALOG,
                             artifact_root=tmp_path / "artifacts")


def _applied_patch(store, git_repo, approvals):
    patch = _mk_patch(store, git_repo)
    return _apply(store, patch, approvals)


# ------------------------------------------------------------- unit: exec

def test_run_tests_success_evidence_manifest(store, git_repo, approvals,
                                             tmp_path):
    patch = _applied_patch(store, git_repo, approvals)
    gw = _gateway(store, tmp_path)
    res = gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                       commands=[{"name": "ok"}])
    assert res["patch_id"] == patch["id"]
    assert res["exec_mode"] == "direct"
    assert res["cwd"] == str(git_repo.resolve())
    assert len(res["runs"]) == 1
    run = res["runs"][0]
    # evidence manifest fields
    assert run["command"] == "ok"
    assert run["argv"] == [_PY, "-c", "print('runner-ok')"]
    assert run["patch_id"] == patch["id"]
    assert run["diff_sha256"] == patch["diff_sha256"]
    assert run["base_commit"] == patch["base_commit"]
    assert run["exit_code"] == 0
    assert run["timed_out"] is False and run["truncated"] is False
    assert run["error"] is None
    assert isinstance(run["duration_ms"], int)
    assert run["stdout_bytes"] > 0
    # artifact file + hash binding
    out = Path(run["stdout_path"]).read_bytes()
    assert hashlib.sha256(out).hexdigest() == run["stdout_sha256"]
    assert b"runner-ok" in out
    # persisted in eng_test_runs and retrievable
    stored = gw.get_run(run["id"])
    assert stored["patch_id"] == patch["id"]
    assert stored["argv"] == run["argv"]
    assert [r["id"] for r in gw.list_runs(patch["id"])] == [run["id"]]


def test_run_tests_nonzero_exit_still_recorded(store, git_repo,
                                               approvals, tmp_path):
    patch = _applied_patch(store, git_repo, approvals)
    gw = _gateway(store, tmp_path)
    res = gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                       commands=["fail"])
    run = res["runs"][0]
    assert run["exit_code"] == 3
    assert run["error"] is None
    assert b"bad" in Path(run["stdout_path"]).read_bytes()


def test_run_tests_timeout(store, git_repo, approvals, tmp_path):
    patch = _applied_patch(store, git_repo, approvals)
    gw = _gateway(store, tmp_path)
    res = gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                       commands=["slow"])
    run = res["runs"][0]
    assert run["timed_out"] is True
    assert run["exit_code"] is None
    assert run["duration_ms"] < 15000  # killed at ~1s, not 30s


def test_run_tests_output_cap_bounds_artifact(store, git_repo,
                                              approvals, tmp_path):
    patch = _applied_patch(store, git_repo, approvals)
    gw = _gateway(store, tmp_path)
    res = gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                       commands=["big"])
    run = res["runs"][0]
    assert run["truncated"] is True
    assert run["stdout_bytes"] == 200001      # true total incl. newline
    on_disk = Path(run["stdout_path"]).stat().st_size
    assert on_disk <= 1024                    # artifact itself is capped
    stored = Path(run["stdout_path"]).read_bytes()
    assert hashlib.sha256(stored).hexdigest() == run["stdout_sha256"]


def test_run_tests_env_is_scrubbed(store, git_repo, approvals, tmp_path,
                                   monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "should-not-leak")
    patch = _applied_patch(store, git_repo, approvals)
    gw = _gateway(store, tmp_path)
    res = gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                       commands=["envcheck"])
    run = res["runs"][0]
    assert run["exit_code"] == 0
    assert Path(run["stdout_path"]).read_text().strip() == "False"


# ------------------------------------------------------- unit: allowlist

def test_run_tests_rejects_arbitrary_commands(store, git_repo,
                                              approvals, tmp_path):
    patch = _applied_patch(store, git_repo, approvals)
    gw = _gateway(store, tmp_path)
    for bad in (["rm"], [{"name": "rm -rf /"}], [{"name": ""}],
                [{"name": "ok", "args": "notalist"}]):
        with pytest.raises(EngStateError):
            gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                         commands=bad)
    # nothing was executed or recorded for rejected selections
    assert gw.list_runs(patch["id"]) == []


def test_run_tests_rejects_escaping_args(store, git_repo, approvals,
                                         tmp_path):
    patch = _applied_patch(store, git_repo, approvals)
    gw = _gateway(store, tmp_path)
    bad_args = [
        ["../outside.py"],
        ["../../etc/passwd"],
        ["/etc/passwd"],
        ["sub/dir/../../x"],
        ["arg with space"],
        ["a;rm -rf /"],
        ["$(whoami)"],
        ["`id`"],
        ["x" * 600],
    ]
    for args in bad_args:
        with pytest.raises(EngStateError):
            gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                         commands=[{"name": "ok", "args": args}])
    # safe relative-path / flag args are accepted
    res = gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                       commands=[{"name": "ok",
                                  "args": ["tests/foo.py", "--maxfail=1"]}])
    assert res["runs"][0]["argv"][-2:] == ["tests/foo.py",
                                           "--maxfail=1"]


def test_catalog_from_config_validation():
    good = catalog_from_config([
        {"name": "pytest", "argv": ["python3", "-m", "pytest"],
         "timeout_s": 30, "max_output_bytes": 4096},
        {"name": "bad name!", "argv": ["x"]},
        {"name": "noargv", "argv": []},
        {"name": "abspath", "argv": ["/bin/sh", "-c", "id"]},
        {"name": "dotdot", "argv": ["../evil"]},
        "not-a-dict",
    ])
    assert good is not None and len(good) == 1
    assert good[0].name == "pytest"
    assert good[0].timeout_s == 30 and good[0].max_output_bytes == 4096
    # non-list → None → caller uses default catalog
    assert catalog_from_config("nope") is None
    assert catalog_from_config(None) is None


def test_catalog_bounds_clamped():
    cat = catalog_from_config([
        {"name": "x", "argv": ["python3"], "timeout_s": 99999,
         "max_output_bytes": 10 ** 9}])
    assert cat[0].timeout_s == 900
    assert cat[0].max_output_bytes == 8 * 1024 * 1024


# ------------------------------------------------------- unit: gating

def test_run_tests_requires_approved_and_applied(store, git_repo,
                                                 approvals, tmp_path):
    gw = _gateway(store, tmp_path)
    patch = _mk_patch(store, git_repo)
    # proposed → 409-ish state error
    with pytest.raises(EngStateError):
        gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                     commands=["ok"])
    # approved but never applied → still no testable tree
    _approve(store, patch, approvals)
    with pytest.raises(EngStateError):
        gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                     commands=["ok"])
    # non-creator non-admin → forbidden even when applied
    out = store.request_apply(patch["id"], "u1", approvals=approvals,
                              v4_principal=_v4p("u1"))
    approvals.decide(_v4p("admin1", admin=True),
                     out["apply_approval_id"], "approve")
    applied = store.apply(patch["id"], "u1", approvals=approvals,
                          v4_principal=_v4p("u1"))
    assert applied["apply_state"] == "applied"
    with pytest.raises(EngForbiddenError):
        gw.run_tests(patch["id"], "u2", workspace_ids=_WS,
                     commands=["ok"])
    # invisible user → not found
    from rama_server.v5.eng.patches import EngNotFoundError
    with pytest.raises(EngNotFoundError):
        gw.run_tests(patch["id"], "u3", workspace_ids=set(),
                     commands=["ok"])
    # admin may run it
    res = gw.run_tests(patch["id"], "admin", is_admin=True,
                       workspace_ids=_WS, commands=["ok"])
    assert res["runs"][0]["exit_code"] == 0


def test_run_tests_uses_isolated_worktree(iso_store, git_repo,
                                          approvals, tmp_path):
    patch = _mk_patch(iso_store, git_repo)
    applied = _apply(iso_store, patch, approvals)
    assert applied["apply_state"] == "verified"
    wt = applied["apply_result"]["worktree_path"]
    assert Path(wt).is_dir()
    # the patched content lives in the worktree, not the repo root
    assert 'print("hello")' in (Path(wt) / "hello.py").read_text()
    assert 'print("hi")' in (git_repo / "hello.py").read_text()
    gw = _gateway(iso_store, tmp_path)
    res = gw.run_tests(patch["id"], "u1", workspace_ids=_WS,
                       commands=["ok"])
    run = res["runs"][0]
    assert run["exec_mode"] == "isolated"
    assert run["cwd"] == str(Path(wt).resolve())


# ------------------------------------------------------------- HTTP

def _eng_settings(tmp_path: Path, enabled: bool, commands=None):
    eng = {"allowed_roots": [str(tmp_path)]}
    if commands is not None:
        eng["test_commands"] = commands
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1",
                                        "localhost"]},
           "v5": {"eng_workspace_v1": enabled, "eng": eng}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _eng_client(tmp_path, enabled=True, commands=None):
    app = create_app(_eng_settings(tmp_path, enabled, commands),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def test_http_flag_off_404(tmp_path):
    with _eng_client(tmp_path, enabled=False) as c:
        u = register(c, "tr_off")
        r = u.req("POST", "/api/v5/eng/patches/patch_x/run-tests",
                  json={})
        assert r.status_code == 404


def test_http_run_tests_end_to_end(tmp_path, git_repo):
    # config catalog requires a bare executable name (PATH-resolved)
    cfg_cmd = [{"name": "smoke", "argv": ["python3", "-c",
                                          "print('http-smoke')"],
                "timeout_s": 10}]
    with _eng_client(tmp_path, enabled=True, commands=cfg_cmd) as c:
        member = register(c, "tr_admin")   # first registrant → admin
        member2 = register(c, "tr_member")  # plain member (patch creator)
        other = register(c, "tr_other")     # plain member, no visibility

        r = member2.req("POST", "/api/v5/eng/repos",
                        json={"path": str(git_repo), "name": "demo"})
        assert r.status_code == 201, r.text
        repo_id = r.json()["repo"]["id"]

        diff = _real_diff(git_repo)
        # no workspace_id → patch is private to creator + admins
        r = member2.req("POST", f"/api/v5/eng/repos/{repo_id}/patches",
                        json={"files_changed": ["hello.py"],
                              "diff": diff})
        assert r.status_code == 201, r.text
        patch = r.json()["patch"]
        pid = patch["id"]

        # not approved → 409
        r = member2.req("POST", f"/api/v5/eng/patches/{pid}/run-tests",
                        json={})
        assert r.status_code == 409, r.text

        member2.req("POST", f"/api/v5/eng/patches/{pid}/submit")
        # admin reviews (is_admin sees private patches; SoD: not creator)
        r = member.req("POST", f"/api/v5/eng/patches/{pid}/review",
                       json={"decision": "approve"})
        assert r.status_code == 200, r.text
        assert r.json()["patch"]["state"] == "approved"

        r = member2.req("POST",
                        f"/api/v5/eng/patches/{pid}/request-apply")
        assert r.status_code == 200, r.text
        aid = r.json()["patch"]["apply_approval_id"]
        r = member2.req("POST", f"/api/v5/eng/patches/{pid}/apply")
        assert r.status_code == 409  # approval still pending
        r = member.req("POST", f"/api/v5/eng/approvals/{aid}/decide",
                       json={"decision": "approve"})
        assert r.status_code == 200, r.text
        r = member2.req("POST", f"/api/v5/eng/patches/{pid}/apply")
        assert r.status_code == 200, r.text
        assert r.json()["patch"]["apply_state"] == "applied"

        # allowlist rejection over HTTP
        r = member2.req("POST",
                        f"/api/v5/eng/patches/{pid}/run-tests",
                        json={"commands": [{"name": "rm"}]})
        assert r.status_code == 409, r.text
        r = member2.req("POST",
                        f"/api/v5/eng/patches/{pid}/run-tests",
                        json={"commands": [{"name": "smoke",
                                            "args": ["../x"]}]})
        assert r.status_code == 409, r.text

        # happy path: configured catalog command runs + evidence returned
        r = member2.req("POST",
                        f"/api/v5/eng/patches/{pid}/run-tests",
                        json={"commands": [{"name": "smoke"}]})
        assert r.status_code == 200, r.text
        result = r.json()["result"]
        assert result["patch_id"] == pid
        assert result["exec_mode"] == "direct"
        run = result["runs"][0]
        assert run["command"] == "smoke"
        assert run["exit_code"] == 0
        assert run["diff_sha256"] == patch["diff_sha256"]
        assert Path(run["stdout_path"]).exists()

        # user with no visibility → 404 (patch is private to creator)
        r = other.req("POST",
                      f"/api/v5/eng/patches/{pid}/run-tests", json={})
        assert r.status_code == 404, r.text
        # admin (not creator) may run it — creator-or-admin rule
        r = member.req("POST",
                       f"/api/v5/eng/patches/{pid}/run-tests",
                       json={"commands": [{"name": "smoke"}]})
        assert r.status_code == 200, r.text
