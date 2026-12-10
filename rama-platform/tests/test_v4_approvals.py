"""Tests for ``rama_server.v4.missions.approvals`` — ApprovalService.

Spec basis:
- ``07_INTELLIGENCE_AND_AGENTS/APPROVAL_AND_EVALUATION.md``: approval is
  scoped, time-bound, revocable and **bound to a specific action
  payload/hash**; approval is not authorization — execution re-checks.
- ``13_IMPLEMENTATION_SCAFFOLDS/schema_v4_direction.sql`` — ``v4_approvals``
  stores ``action_payload_hash``, ``status`` (default 'pending'),
  ``expires_at``, ``decided_by/at``, ``revoked_at``.

Uses a real sqlite file under ``tmp_path``.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from conftest_v4 import require_v4, tmp_sqlite_path

mod = require_v4("missions")

Principal = getattr(mod, "Principal", None)
ApprovalService = getattr(mod, "ApprovalService", None)
payload_hash = getattr(mod, "payload_hash", None)
ApprovalError = getattr(mod, "ApprovalError", Exception)
ApprovalStateError = getattr(mod, "ApprovalStateError", ApprovalError)
ApprovalNotFoundError = getattr(mod, "ApprovalNotFoundError", ApprovalError)
ForbiddenError = getattr(mod, "ForbiddenError", Exception)

pytestmark = pytest.mark.skipif(
    ApprovalService is None or Principal is None or payload_hash is None,
    reason="v4.missions.approvals not landed",
)


def principal(**over):
    base = dict(tenant_id="tenant-1", user_id="u-requester",
                workspace_ids=("ws-1",), is_admin=False)
    base.update(over)
    return Principal(**base)


@pytest.fixture
def service(tmp_path):
    svc = ApprovalService(tmp_sqlite_path(tmp_path, "approvals.sqlite3"))
    yield svc
    svc.close()


ACTION_PAYLOAD = {"tool": "web.fetch", "url": "https://example.com/report"}


def create_approval(svc, principal_=None, **over):
    p = principal_ or principal()
    base = dict(
        action_type="agent.tool_call",
        action_payload=dict(ACTION_PAYLOAD),
        purpose="Fetch source for mission",
        consequence="external network fetch",
        reversible=True,
        approver_id="u-approver",
    )
    base.update(over)
    return svc.create(p, **base)


# ------------------------------------------------------------- creation


def test_create_binds_payload_hash(service):
    req = create_approval(service)
    assert req["id"].startswith("apr_")
    assert req["status"] == "pending"
    assert req["requested_by"] == "u-requester"
    expected = payload_hash(ACTION_PAYLOAD)
    assert req["action_payload_hash"] == expected


def test_payload_hash_is_canonical_and_stable():
    a = {"x": 1, "y": [2, 3]}
    b = {"y": [2, 3], "x": 1}  # key order must not matter
    assert payload_hash(a) == payload_hash(b)
    assert payload_hash(a) != payload_hash({"x": 1, "y": [2, 4]})


def test_create_requires_fields(service):
    with pytest.raises(ApprovalError):
        create_approval(service, action_type="")
    with pytest.raises(ApprovalError):
        create_approval(service, action_payload=["not", "dict"])
    with pytest.raises(ApprovalError):
        create_approval(service, purpose="")
    with pytest.raises(ApprovalError):
        create_approval(service, consequence="")


def test_create_emits_approval_requested_event(service, tmp_path):
    db = tmp_sqlite_path(tmp_path, "approvals.sqlite3")
    create_approval(service)
    con = sqlite3.connect(str(db))
    try:
        types = [r[0] for r in con.execute(
            "SELECT event_type FROM v4_domain_events")]
    finally:
        con.close()
    assert "approval.requested" in types


# ---------------------------------------------------------------- decide


def test_approve_with_matching_hash(service):
    req = create_approval(service)
    approver = principal(user_id="u-approver", workspace_ids=())
    decided = service.decide(
        approver, req["id"], "approve",
        decision_payload_hash=req["action_payload_hash"])
    assert decided["status"] == "approved"
    assert decided["decided_by"] == "u-approver"
    assert decided["decided_at"]


def test_decide_with_wrong_payload_hash_rejected(service):
    req = create_approval(service)
    approver = principal(user_id="u-approver", workspace_ids=())
    with pytest.raises(ApprovalStateError):
        service.decide(approver, req["id"], "approve",
                       decision_payload_hash="0" * 64)
    # Still pending afterwards.
    assert service.get(approver, req["id"])["status"] == "pending"


def test_requester_cannot_decide_own_request(service):
    req = create_approval(service)
    with pytest.raises(ForbiddenError):
        service.decide(principal(), req["id"], "approve")


def test_deny_marks_denied(service):
    req = create_approval(service)
    approver = principal(user_id="u-approver", workspace_ids=())
    decided = service.decide(approver, req["id"], "deny")
    assert decided["status"] == "denied"
    # Second decision on a non-pending approval fails.
    with pytest.raises(ApprovalStateError):
        service.decide(approver, req["id"], "approve")


def test_invalid_decision_value_rejected(service):
    req = create_approval(service)
    approver = principal(user_id="u-approver", workspace_ids=())
    with pytest.raises(ApprovalError):
        service.decide(approver, req["id"], "maybe")


def test_expired_approval_cannot_be_decided(service):
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    req = create_approval(service, expires_at=past)
    approver = principal(user_id="u-approver", workspace_ids=())
    with pytest.raises(ApprovalStateError):
        service.decide(approver, req["id"], "approve")
    # Lazy expiry flip is persisted.
    assert service.get(approver, req["id"])["status"] == "expired"


def test_get_unknown_approval_not_found(service):
    with pytest.raises(ApprovalNotFoundError):
        service.get(principal(user_id="u-approver"), "apr_missing")


# ------------------------------------------------- execution-time recheck


def test_validate_for_execution_requires_approved(service):
    approver = principal(user_id="u-approver", workspace_ids=())
    # No approval at all -> error.
    with pytest.raises(ApprovalStateError):
        service.validate_for_execution(
            approver, action_type="agent.tool_call",
            action_payload=dict(ACTION_PAYLOAD))


def test_validate_for_execution_binds_exact_payload(service):
    req = create_approval(service)
    approver = principal(user_id="u-approver", workspace_ids=())
    service.decide(approver, req["id"], "approve")
    # Exact payload passes.
    ok = service.validate_for_execution(
        approver, action_type="agent.tool_call",
        action_payload=dict(ACTION_PAYLOAD))
    assert ok["id"] == req["id"]
    # Tampered payload does NOT reuse the approval.
    with pytest.raises(ApprovalStateError):
        service.validate_for_execution(
            approver, action_type="agent.tool_call",
            action_payload={"tool": "web.fetch",
                            "url": "https://evil.example"})


def test_find_valid_returns_none_without_approval(service):
    assert service.find_valid(
        tenant_id="tenant-1", action_type="agent.tool_call",
        action_payload=dict(ACTION_PAYLOAD)) is None


def test_find_valid_returns_record_after_approval(service):
    req = create_approval(service)
    approver = principal(user_id="u-approver", workspace_ids=())
    service.decide(approver, req["id"], "approve")
    found = service.find_valid(
        tenant_id="tenant-1", action_type="agent.tool_call",
        action_payload=dict(ACTION_PAYLOAD))
    assert found is not None and found["id"] == req["id"]


# ---------------------------------------------------------------- revoke


def test_revoke_approved_grant(service):
    req = create_approval(service)
    approver = principal(user_id="u-approver", workspace_ids=())
    service.decide(approver, req["id"], "approve")
    revoked = service.revoke(principal(user_id="u-requester"), req["id"],
                             note="no longer needed")
    assert revoked["status"] == "revoked"
    assert revoked["revoked_at"]
    # Revoked approval no longer validates for execution.
    with pytest.raises(ApprovalStateError):
        service.validate_for_execution(
            approver, action_type="agent.tool_call",
            action_payload=dict(ACTION_PAYLOAD))


def test_cannot_revoke_pending_or_denied(service):
    req = create_approval(service)
    # Requester may attempt revoke (visibility+ownership ok) but a pending
    # approval is not revocable -> ApprovalStateError.
    with pytest.raises(ApprovalStateError):
        service.revoke(principal(), req["id"])
