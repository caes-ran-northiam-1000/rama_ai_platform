"""Security regression tests for v4 agent runs (AGT-001 / AGT-003).

- AGT-001: an L1 run's ``approval_token``/``approval_id`` is a *reference*
  resolved server-side against ``v4_approvals`` — arbitrary strings are
  denied (HTTP 403), missing approvals stay ``pending_approval``, and only
  ``approved``, unexpired, unrevoked, payload-bound records execute.
- AGT-003: every tool call in a run goes through ``ToolSandbox`` — path
  args are denied for non-filesystem tools, timeouts fire, and handlers
  cannot bypass the guard by registry choice.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v4.agents.manifest import AgentManifest, AgentManifestStore
from rama_server.v4.agents.policy import ApprovalToken, ToolGrant, payload_hash
from rama_server.v4.agents.runtime import AgentRunner
from rama_server.v4.agents.sandbox import SandboxConfig, ToolSandbox
from rama_server.v4.agents.tools import ToolRegistry
from rama_server.v4.missions._common import Principal as V4Principal
from rama_server.v4.missions.approvals import (
    ApprovalService,
    payload_hash as approval_payload_hash,
)

from conftest import register


def _manifest(*, autonomy: int = 1, state: str = "enabled",
              agent_id: str = "l1agent", tools=(), scopes=("mission:read",)):
    return AgentManifest(
        agent_id=agent_id, version="1.0.0", purpose="test agent",
        state=state, autonomy_level=autonomy,
        tools=tuple(tools), data_scopes=tuple(scopes),
        allowed_scopes=tuple(scopes),
    )


def _runner(**kw) -> AgentRunner:
    kw.setdefault("manifest_store", None)
    kw.setdefault("run_store", None)
    return AgentRunner(**kw)


# ======================================================================
# AGT-001 — unit level (AgentRunner + approval_resolver)
# ======================================================================

def _action_payload(manifest, inputs=None, tenant_id="default",
                    workspace_id=None):
    return AgentRunner.approval_action_payload(
        manifest, inputs or {}, tenant_id=tenant_id,
        workspace_id=workspace_id)


def _resolver_for(record_status="approved", *, payload=None,
                  manifest=None, inputs=None, verdict_hash=True):
    """Resolver mimicking the HTTP wiring: verifies payload binding."""
    payload = payload if payload is not None else _action_payload(
        manifest, inputs)
    expected = payload_hash(payload)

    def resolve(ref, action_payload):
        if action_payload != payload:
            return {"status": "invalid", "id": ref,
                    "reason": "action payload mismatch"}
        if ref != "good-ref":
            return None
        verdict = {"id": "apr-1", "status": record_status,
                   "decided_by": "approver-1"}
        if verdict_hash:
            verdict["payload_hash"] = expected
        return verdict

    return resolve


def test_l1_no_token_stays_pending():
    runner = _runner()
    res = runner.run(_manifest(autonomy=1), inputs={})
    assert res.status == "pending_approval"
    assert res.approval is None


def test_l1_arbitrary_string_denied_without_resolver():
    """AGT-001 repro: any non-empty string used to execute the run."""
    runner = _runner()  # no approval_resolver configured -> fail closed
    res = runner.run(_manifest(autonomy=1), inputs={},
                     approval_token="definitely-not-an-approval")
    assert res.status == "denied"
    assert "approval" in (res.error or "").lower()


def test_l1_arbitrary_string_denied_when_resolver_finds_nothing():
    runner = _runner(approval_resolver=lambda ref, payload: None)
    res = runner.run(_manifest(autonomy=1), inputs={},
                     approval_token="random-string")
    assert res.status == "denied"
    assert res.approval is not None
    assert res.approval["status"] == "invalid"


def test_l1_pending_approval_record_stays_pending():
    m = _manifest(autonomy=1)
    runner = _runner(approval_resolver=_resolver_for("pending", manifest=m))
    res = runner.run(m, inputs={}, approval_token="good-ref")
    assert res.status == "pending_approval"
    assert res.approval["status"] == "pending"


def test_l1_approved_record_executes():
    m = _manifest(autonomy=1)
    runner = _runner(approval_resolver=_resolver_for(
        "approved", manifest=m, inputs={"k": "v"}))
    res = runner.run(m, inputs={"k": "v"}, approval_id="good-ref")
    assert res.status == "completed", res.error
    assert res.approval["status"] == "approved"
    assert res.approval["id"] == "apr-1"


def test_l1_wrong_payload_hash_denied():
    m = _manifest(autonomy=1)

    # Resolver approves but binds the verdict to a DIFFERENT payload hash.
    def resolve(ref, action_payload):
        if ref != "good-ref":
            return None
        return {"id": "apr-1", "status": "approved",
                "payload_hash": payload_hash({"different": "run"})}

    runner = _runner(approval_resolver=resolve)
    res = runner.run(m, inputs={"k": "v"}, approval_token="good-ref")
    assert res.status == "denied"
    assert "payload" in (res.error or "").lower()


def test_l1_expired_or_revoked_record_denied():
    m = _manifest(autonomy=1)
    for status in ("expired", "revoked", "denied", "mismatch"):
        runner = _runner(
            approval_resolver=_resolver_for(status, manifest=m))
        res = runner.run(m, inputs={}, approval_token="good-ref")
        assert res.status == "denied", status
        assert res.approval["status"] == status


def test_l1_approval_token_object_payload_binding():
    """Resolver-issued ApprovalToken must match the run payload hash."""
    m = _manifest(autonomy=1)
    payload = _action_payload(m, {"a": 1})
    good = ApprovalToken.issue(token_id="tok-1", tool_id="agent.run",
                               scope="agent.run", payload=payload,
                               granted_by="approver")

    def resolve(ref, action_payload):
        assert action_payload == payload
        return good if ref == "tok-ref" else None

    runner = _runner(approval_resolver=resolve)
    res = runner.run(m, inputs={"a": 1}, approval_token="tok-ref")
    assert res.status == "completed", res.error

    # Token bound to a different payload must not satisfy the run.
    bad = ApprovalToken.issue(token_id="tok-2", tool_id="agent.run",
                              scope="agent.run", payload={"evil": True})
    runner2 = _runner(approval_resolver=lambda ref, p: bad)
    res2 = runner2.run(m, inputs={"a": 1}, approval_token="tok-ref")
    assert res2.status == "denied"


# ======================================================================
# AGT-003 — sandbox guard in the normal run path
# ======================================================================

def _calc_tool(calls):
    def handler(args, ctx):
        calls.append(dict(args))
        return {"ok": True, "args": args}
    return ToolRegistry().register_callable(
        "calc.read", handler, scopes=frozenset({"calc:read"}))


def test_sandbox_denies_path_arg_for_non_filesystem_tool():
    calls = []
    reg = ToolRegistry()
    reg.register(_calc_tool(calls))
    m = _manifest(autonomy=2, agent_id="calc-agent",
                  tools=(ToolGrant(tool_id="calc.read",
                                   scopes=frozenset({"calc:read"})),),
                  scopes=("calc:read",))
    runner = _runner(tool_registry=reg)
    res = runner.run(
        m, inputs={},
        plan=[{"tool": "calc.read",
               "arguments": {"path": "../../etc/passwd"}}])
    assert res.status == "denied"
    assert calls == []  # handler never executed
    assert any(d["tool_id"] == "calc.read" and d["decision"] == "deny"
               for d in res.policy_decisions) or \
        any(t["tool_id"] == "calc.read" and not t["ok"]
            for t in res.tools_called)


def test_sandbox_allows_benign_args_same_tool():
    calls = []
    reg = ToolRegistry()
    reg.register(_calc_tool(calls))
    m = _manifest(autonomy=2, agent_id="calc-agent",
                  tools=(ToolGrant(tool_id="calc.read",
                                   scopes=frozenset({"calc:read"})),),
                  scopes=("calc:read",))
    runner = _runner(tool_registry=reg)
    res = runner.run(
        m, inputs={},
        plan=[{"tool": "calc.read", "arguments": {"path": "notes.txt"}}])
    assert res.status == "completed", res.error
    assert calls == [{"path": "notes.txt"}]


def test_sandbox_timeout_fails_run():
    def slow(args, ctx):
        time.sleep(0.5)
        return {"ok": True}

    reg = ToolRegistry()
    reg.register_callable("slow.tool", slow,
                          scopes=frozenset({"calc:read"}))
    m = _manifest(autonomy=2, agent_id="slow-agent",
                  tools=(ToolGrant(tool_id="slow.tool",
                                   scopes=frozenset({"calc:read"})),),
                  scopes=("calc:read",))
    sandbox = ToolSandbox(config=SandboxConfig(timeout_seconds=0.05))
    runner = _runner(tool_registry=reg, tool_sandbox=sandbox)
    res = runner.run(m, inputs={},
                     plan=[{"tool": "slow.tool", "arguments": {}}])
    assert res.status == "failed"
    assert "timeout" in (res.error or "").lower()
    assert sandbox.reports and sandbox.reports[-1].timed_out


def test_sandbox_reports_recorded_for_audit():
    calls = []
    reg = ToolRegistry()
    reg.register(_calc_tool(calls))
    sandbox = ToolSandbox()
    m = _manifest(autonomy=2, agent_id="calc-agent",
                  tools=(ToolGrant(tool_id="calc.read",
                                   scopes=frozenset({"calc:read"})),),
                  scopes=("calc:read",))
    runner = _runner(tool_registry=reg, tool_sandbox=sandbox)
    runner.run(m, inputs={},
               plan=[{"tool": "calc.read", "arguments": {"q": "hi"}}])
    assert sandbox.reports, "sandbox produced no audit report"
    rep = sandbox.reports[-1]
    assert rep.tool_id == "calc.read" and rep.ok


# ======================================================================
# HTTP level — /api/v4/agents/{ref}/run
# ======================================================================

def _settings(tmp_path: Path, *, v4: bool = True):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v4": {"v4_core_v1": v4},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def v4_env(tmp_path):
    settings = _settings(tmp_path)
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    with TestClient(app) as client:
        admin = register(client, "agentadmin")
        yield {"client": client, "admin": admin,
               "db": settings.data_root / "v4.sqlite3",
               "tenant": "default"}


def _seed_manifest(db: Path, manifest: AgentManifest) -> None:
    AgentManifestStore(db).save(manifest)


def _file_approval(db: Path, *, tenant: str, action_payload: dict,
                   user_id: str, approve: bool = True,
                   action_type: str = "agent.run") -> str:
    principal = V4Principal(tenant_id=tenant, user_id=user_id,
                            workspace_ids=(), is_admin=True)
    with ApprovalService(db) as svc:
        rec = svc.create(
            principal, action_type=action_type,
            action_payload=action_payload,
            purpose="approve agent run", consequence="agent executes")
        if approve:
            svc.decide(principal, rec["id"], "approve")
        return rec["id"]


def test_http_l1_arbitrary_approval_token_gets_403(v4_env):
    admin = v4_env["admin"]
    _seed_manifest(v4_env["db"], _manifest(autonomy=1))
    r = admin.req("POST", "/api/v4/agents/l1agent/run",
                  json={"approval_token": "not-a-real-approval"})
    assert r.status_code == 403, r.text


def test_http_l1_missing_approval_returns_pending(v4_env):
    admin = v4_env["admin"]
    _seed_manifest(v4_env["db"], _manifest(autonomy=1))
    r = admin.req("POST", "/api/v4/agents/l1agent/run", json={})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_approval"


def test_http_l1_valid_approval_executes(v4_env):
    admin = v4_env["admin"]
    m = _manifest(autonomy=1)
    _seed_manifest(v4_env["db"], m)
    payload = _action_payload(m, {}, tenant_id=v4_env["tenant"])
    # sanity: missions approval hash binds this exact payload
    assert approval_payload_hash(payload)
    approval_id = _file_approval(
        v4_env["db"], tenant=v4_env["tenant"], action_payload=payload,
        user_id="agentadmin", approve=True)
    r = admin.req("POST", "/api/v4/agents/l1agent/run",
                  json={"approval_id": approval_id})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "completed", body
    assert body["approval"]["status"] == "approved"
    assert body["approval"]["id"] == approval_id


def test_http_l1_pending_approval_record_returns_pending(v4_env):
    admin = v4_env["admin"]
    m = _manifest(autonomy=1)
    _seed_manifest(v4_env["db"], m)
    payload = _action_payload(m, {}, tenant_id=v4_env["tenant"])
    approval_id = _file_approval(
        v4_env["db"], tenant=v4_env["tenant"], action_payload=payload,
        user_id="agentadmin", approve=False)
    r = admin.req("POST", "/api/v4/agents/l1agent/run",
                  json={"approval_id": approval_id})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_approval"


def test_http_l1_approval_for_different_payload_rejected(v4_env):
    admin = v4_env["admin"]
    m = _manifest(autonomy=1)
    _seed_manifest(v4_env["db"], m)
    # Approval bound to different inputs than the run supplies.
    payload = _action_payload(m, {"other": "inputs"},
                              tenant_id=v4_env["tenant"])
    approval_id = _file_approval(
        v4_env["db"], tenant=v4_env["tenant"], action_payload=payload,
        user_id="agentadmin", approve=True)
    r = admin.req("POST", "/api/v4/agents/l1agent/run",
                  json={"approval_id": approval_id,
                        "inputs": {"k": "v"}})
    assert r.status_code == 403, r.text
