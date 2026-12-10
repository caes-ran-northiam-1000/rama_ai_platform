"""Part-7 tests — GET /api/v5/trust/summary governance snapshot.

Covers: flag gating (off → 404 after auth), aggregation across the existing
stores (``v5_claims``, ``context_items``, ``v4_approvals``, agent supervisor
quarantine, tool-audit deny events, ``v5.*`` flag states), admin-vs-owner
scoping, and graceful degradation when optional stores are unreachable.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v4.missions import _common as v4_common
from rama_server.v5.agents.supervisor import AgentSupervisor
from rama_server.v5.context.service import ContextService
from rama_server.v5.evidence.claims import (
    DOMAIN_PERSONAL, DOMAIN_RESEARCH, ClaimLedgerService)
from rama_server.v5.tools.gateway import InMemoryToolGateway, ToolAuditEvent

from conftest import register


def make_trust_settings(tmp_path: Path, *, v5: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": {"trust_v1": True} if v5 is None else v5}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def trust_factory(tmp_path):
    def build(**kw):
        return create_app(make_trust_settings(tmp_path, **kw),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def trust_client(trust_factory):
    with TestClient(trust_factory()) as c:
        yield c


def _admin(c: TestClient):
    return register(c, "admin")


def _user(c: TestClient, name: str):
    return register(c, name)


def _data_root(c: TestClient) -> Path:
    return Path(c.app.state.settings.data_root)


# ------------------------------------------------------------------ seeders --

def _add_claim(c: TestClient, *, owner_id: str, status: str = "asserted",
               domain: str = DOMAIN_RESEARCH, text: str = "c") -> None:
    svc = ClaimLedgerService(_data_root(c) / "v5_evidence.sqlite3",
                             domain=domain)
    try:
        svc.create_claim(text, status=status, asserted_by="test",
                         asserted_by_kind="user", owner_id=owner_id)
    finally:
        svc.close()


def _add_context(c: TestClient, *, owner_id: str, content: str = "item",
                 kind: str = "fact",
                 source: str = "user_statement") -> None:
    svc = ContextService(_data_root(c) / "v5_context.sqlite3")
    kwargs = {}
    if kind == "inferred_pattern":
        kwargs = {"confidence": 0.8, "evidence": ["obs-1"]}
    svc.create({"user_id": owner_id}, content, kind=kind, source=source,
               **kwargs)


def _add_approval(c: TestClient, *, requested_by: str,
                  status: str = "pending",
                  approver_id: str | None = None) -> None:
    path = _data_root(c) / "v4.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        v4_common.ensure_schema(conn)
        conn.execute(
            "INSERT INTO v4_approvals (id, tenant_id, requested_by, "
            "approver_id, action_type, action_payload_hash, consequence, "
            "status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (f"apr_{requested_by}_{status}_{time.time_ns()}", "default",
             requested_by, approver_id, "test.action", "hash", "low",
             status, "2026-01-01T00:00:00+00:00"))
        conn.commit()
    finally:
        conn.close()


def _add_supervisor(c: TestClient, quarantined: int = 1) -> AgentSupervisor:
    sup = AgentSupervisor(invalid_output_threshold=1)
    for i in range(quarantined):
        aid = f"agent-q{i}"
        sup.register(aid, "test.profile")
        sup.record_invalid_output(aid, reason="bad output")
    sup.register("agent-ok", "test.profile")
    sup.heartbeat("agent-ok")
    c.app.state.v5_agent_supervisor = sup
    return sup


def _add_denials(c: TestClient, events: list[ToolAuditEvent]) -> None:
    gw = InMemoryToolGateway([])
    sink = gw.audit_sink
    for ev in events:
        sink.events.append(ev)
    c.app.state.v5_tool_gateway = gw


def _deny(tool_id: str, principal_id: str | None, reason: str = "denied"):
    return ToolAuditEvent(ts=time.time(), tool_id=tool_id,
                          tool_version=None, principal_id=principal_id,
                          decision="deny", reason=reason)


# -------------------------------------------------------------------- gating --

def test_flag_off_returns_404_after_auth(client):
    """Default settings have no v5 section → flag off → 404 for authed."""
    r = client.get("/api/v5/trust/summary")
    assert r.status_code == 401
    admin = _admin(client)
    assert admin.req("GET", "/api/v5/trust/summary").status_code == 404


def test_flag_on_empty_summary(trust_client):
    admin = _admin(trust_client)
    body = admin.req("GET", "/api/v5/trust/summary").json()
    assert body["schema_version"] == "v5.trust/1"
    assert body["scope"] == "admin"
    assert body["claims"]["total"] == 0
    assert body["context_items"]["total"] == 0
    assert body["approvals"] == {"total": 0, "pending": 0, "by_status": {}}
    # nothing wired → degraded sections, not errors
    assert body["agents"] == {"reachable": False, "total": None,
                              "quarantined": None,
                              "quarantined_agent_ids": []}
    assert body["security_denials"]["available"] is False
    assert body["security_denials"]["recent"] == []
    # flag states: trust on, everything else default-off
    assert body["flags"]["v5.trust"] is True
    assert body["flags"]["v5.activity"] is False
    assert body["flags"]["v5.eng_workspace"] is False


# --------------------------------------------------------------- aggregation --

def test_admin_sees_aggregated_counts(trust_client):
    admin = _admin(trust_client)
    aid = admin.data["user_id"]

    _add_claim(trust_client, owner_id=aid, status="asserted")
    _add_claim(trust_client, owner_id=aid, status="supported")
    _add_claim(trust_client, owner_id=aid, status="supported",
               domain=DOMAIN_PERSONAL)
    _add_context(trust_client, owner_id=aid, content="likes tea")
    _add_context(trust_client, owner_id=aid, content="works nights",
                 kind="inferred_pattern", source="system_inference")
    _add_approval(trust_client, requested_by=aid, status="pending")
    _add_approval(trust_client, requested_by=aid, status="approved")
    _add_supervisor(trust_client, quarantined=2)
    _add_denials(trust_client, [
        _deny("tool.a", aid), _deny("tool.b", aid, "scope"),
        ToolAuditEvent(ts=time.time(), tool_id="tool.c",
                       tool_version=None, principal_id=aid,
                       decision="allow"),
    ])

    body = admin.req("GET", "/api/v5/trust/summary").json()

    claims = body["claims"]
    assert claims["total"] == 3
    assert claims["by_status"]["asserted"] == 1
    assert claims["by_status"]["supported"] == 2
    assert claims["by_domain"][DOMAIN_RESEARCH] == 2
    assert claims["by_domain"][DOMAIN_PERSONAL] == 1

    ctx = body["context_items"]
    assert ctx["total"] == 2
    assert ctx["by_epistemic"]["user_stated"] == 1
    assert ctx["by_epistemic"]["system_inferred"] == 1

    appr = body["approvals"]
    assert appr["total"] == 2
    assert appr["pending"] == 1
    assert appr["by_status"]["approved"] == 1

    agents = body["agents"]
    assert agents["reachable"] is True
    assert agents["total"] == 3
    assert agents["quarantined"] == 2
    assert agents["quarantined_agent_ids"] == ["agent-q0", "agent-q1"]

    denials = body["security_denials"]
    assert denials["available"] is True
    assert denials["total"] == 2  # allow event excluded
    assert {d["tool_id"] for d in denials["recent"]} == {"tool.a", "tool.b"}


# ------------------------------------------------------------------ scoping --

def test_owner_scoping(trust_client):
    admin = _admin(trust_client)
    alice = _user(trust_client, "alice")
    bob = _user(trust_client, "bob")
    aid, x, y = (admin.data["user_id"], alice.data["user_id"],
                 bob.data["user_id"])

    _add_claim(trust_client, owner_id=x, status="asserted")
    _add_claim(trust_client, owner_id=y, status="contested")
    _add_claim(trust_client, owner_id=aid, status="withdrawn")
    _add_context(trust_client, owner_id=x, content="alice fact")
    _add_context(trust_client, owner_id=y, content="bob fact")
    _add_approval(trust_client, requested_by=x, status="pending")
    _add_approval(trust_client, requested_by=y, status="pending")
    _add_denials(trust_client, [_deny("tool.x", x), _deny("tool.y", y)])

    alice_body = alice.req("GET", "/api/v5/trust/summary").json()
    assert alice_body["scope"] == "owner"
    assert alice_body["claims"]["total"] == 1
    assert alice_body["claims"]["by_status"]["asserted"] == 1
    assert alice_body["context_items"]["total"] == 1
    assert alice_body["approvals"]["pending"] == 1
    assert alice_body["security_denials"]["total"] == 1
    assert alice_body["security_denials"]["recent"][0]["tool_id"] == "tool.x"

    bob_body = bob.req("GET", "/api/v5/trust/summary").json()
    assert bob_body["claims"]["total"] == 1
    assert bob_body["claims"]["by_status"]["contested"] == 1
    assert bob_body["security_denials"]["total"] == 1

    admin_body = admin.req("GET", "/api/v5/trust/summary").json()
    assert admin_body["claims"]["total"] == 3
    assert admin_body["approvals"]["pending"] == 2
    assert admin_body["security_denials"]["total"] == 2


def test_approver_sees_pending_approval(trust_client):
    """Non-admin approver named on a pending approval sees it in scope."""
    admin = _admin(trust_client)
    alice = _user(trust_client, "alice")
    aid, x = admin.data["user_id"], alice.data["user_id"]
    _add_approval(trust_client, requested_by=aid, status="pending",
                  approver_id=x)

    body = alice.req("GET", "/api/v5/trust/summary").json()
    assert body["approvals"]["pending"] == 1
    # …but alice did not request it → claims/context stay empty
    assert body["claims"]["total"] == 0
