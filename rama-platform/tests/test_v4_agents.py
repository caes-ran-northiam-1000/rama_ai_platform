"""Tests for ``rama_server.v4.agents`` — policy, manifest, tools.

Spec basis:
- ``13_IMPLEMENTATION_SCAFFOLDS/agent_policy.py`` — deny-by-default
  ``authorize_tool_call``.
- ``07_INTELLIGENCE_AND_AGENTS/AGENT_FRAMEWORK.md`` + ``APPROVAL_AND_EVALUATION.md``
  — bounded manifests, lifecycle draft->...->deprecated, approval tokens that
  are scoped, time-bound and bound to an action payload hash.
- ``11_SECURITY_PRIVACY_GOVERNANCE`` — deny-by-default authorization.

``agents/__init__`` eagerly imports ``.runtime`` which may land later, so the
tests import the submodules directly via ``import_v4_sub`` (stub-package
trick in ``conftest_v4``) — they activate as each file lands.
"""
from __future__ import annotations

import time

import pytest

from conftest_v4 import require_v4_sub, tmp_sqlite_path

policy = require_v4_sub("agents", "policy")
manifest_mod = require_v4_sub("agents", "manifest")
tools_mod = import_ok = None
try:
    tools_mod = require_v4_sub("agents", "tools")
except Exception:  # noqa: BLE001
    tools_mod = None

ToolGrant = getattr(policy, "ToolGrant", None)
ApprovalToken = getattr(policy, "ApprovalToken", None)
PolicyDecision = getattr(policy, "PolicyDecision", None)
authorize_tool_call = getattr(policy, "authorize_tool_call", None)
evaluate_tool_call = getattr(policy, "evaluate_tool_call", None)
verify_approval = getattr(policy, "verify_approval", None)
payload_hash = getattr(policy, "payload_hash", None)

AgentManifest = getattr(manifest_mod, "AgentManifest", None)
AgentManifestStore = getattr(manifest_mod, "AgentManifestStore", None)
AgentStateError = getattr(manifest_mod, "AgentStateError", ValueError)
LIFECYCLE_STATES = getattr(manifest_mod, "LIFECYCLE_STATES", ())

pytestmark = pytest.mark.skipif(
    ToolGrant is None or authorize_tool_call is None,
    reason="v4.agents.policy not landed",
)


def grant(tool_id="web.search", scopes=("web:read",), side_effecting=False,
          requires_approval=False):
    return ToolGrant(tool_id=tool_id, scopes=frozenset(scopes),
                     side_effecting=side_effecting,
                     requires_approval=requires_approval)


def authz(**kw):
    base = dict(requested_tool="web.search", requested_scope="web:read",
                grants=(), approval_granted=False)
    base.update(kw)
    return authorize_tool_call(**base)


# ------------------------------------------------- deny-by-default policy


def test_ungranted_tool_denied():
    with pytest.raises(PermissionError):
        authz(requested_tool="shell.exec",
              grants=(grant("web.search"),))


def test_ungranted_scope_denied():
    with pytest.raises(PermissionError):
        authz(requested_scope="admin:write",
              grants=(grant("web.search", scopes=("web:read",)),))


def test_empty_grants_deny_everything():
    with pytest.raises(PermissionError):
        authz(grants=())


def test_granted_tool_and_scope_allowed():
    authz(grants=(grant("web.search", scopes=("web:read",)),))  # no raise


def test_side_effecting_requires_approval():
    g = grant("web.fetch", scopes=("web:read",), side_effecting=True,
              requires_approval=True)
    with pytest.raises(PermissionError):
        authz(requested_tool="web.fetch", grants=(g,))
    # coarse scaffold flag satisfies only when no tokens supplied
    authz(requested_tool="web.fetch", grants=(g,), approval_granted=True)


def test_evaluate_tool_call_returns_decision():
    if evaluate_tool_call is None:
        pytest.skip("evaluate_tool_call not exported")
    d = evaluate_tool_call(requested_tool="nope", requested_scope="x",
                           grants=())
    assert d.allowed is False
    assert isinstance(d.reason, str) and d.reason
    d2 = evaluate_tool_call(
        requested_tool="web.search", requested_scope="web:read",
        grants=(grant("web.search", scopes=("web:read",)),))
    assert d2.allowed is True


# ------------------------------------------------------- approval tokens


def test_approval_token_binds_payload_hash():
    if ApprovalToken is None or verify_approval is None or payload_hash is None:
        pytest.skip("ApprovalToken/verify_approval/payload_hash not landed")
    payload = {"tool": "web.fetch", "url": "https://example.com"}
    tok = ApprovalToken.issue(token_id="t1", tool_id="web.fetch",
                              scope="web:read", payload=payload,
                              granted_by="u-admin", ttl_seconds=60)
    assert tok.payload_hash == payload_hash(payload)
    assert verify_approval(tok, tool_id="web.fetch", scope="web:read",
                           payload=payload) is True
    # Different payload -> not reusable.
    assert verify_approval(
        tok, tool_id="web.fetch", scope="web:read",
        payload={"tool": "web.fetch", "url": "https://evil.example"}
    ) is False


def test_approval_token_expiry_and_revocation():
    if ApprovalToken is None or verify_approval is None:
        pytest.skip("ApprovalToken/verify_approval not landed")
    now = time.time()
    expired = ApprovalToken.issue(token_id="t2", tool_id="web.fetch",
                                  scope="web:read", payload={"a": 1},
                                  ttl_seconds=-1, now=now)
    assert verify_approval(expired, tool_id="web.fetch", scope="web:read",
                           payload={"a": 1}, now=now) is False
    revoked = ApprovalToken.issue(token_id="t3", tool_id="web.fetch",
                                  scope="web:read", payload={"a": 1})
    object.__setattr__(revoked, "revoked", True)  # frozen dataclass
    assert verify_approval(revoked, tool_id="web.fetch", scope="web:read",
                           payload={"a": 1}) is False


def test_authorize_with_valid_token_allows_side_effecting():
    if ApprovalToken is None:
        pytest.skip("ApprovalToken not landed")
    g = grant("web.fetch", scopes=("web:read",), side_effecting=True,
              requires_approval=True)
    payload = {"url": "https://example.com"}
    tok = ApprovalToken.issue(token_id="t4", tool_id="web.fetch",
                              scope="web:read", payload=payload)
    authz(requested_tool="web.fetch", grants=(g,), approval_tokens=(tok,),
          payload=payload)
    # Token bound to a different payload must NOT satisfy the check.
    with pytest.raises(PermissionError):
        authz(requested_tool="web.fetch", grants=(g,),
              approval_tokens=(tok,), payload={"url": "https://other.example"})


# ------------------------------------------------------------- manifest


@pytest.mark.skipif(AgentManifest is None, reason="AgentManifest not landed")
class TestAgentManifest:
    BASE = dict(agent_id="researcher", version="1.0.0", purpose="Research",
                input_schema={}, output_schema={}, allowed_tools=(),
                allowed_scopes=("mission:read",), max_runtime_seconds=300,
                max_tool_calls=10)

    def test_validate_limits_accepts_valid(self):
        AgentManifest(**self.BASE).validate()

    @pytest.mark.parametrize("over", [
        {"max_runtime_seconds": 99999}, {"max_runtime_seconds": 0},
        {"max_tool_calls": 101}, {"max_tool_calls": -1},
        {"autonomy_level": 5}, {"autonomy_level": -1},
        {"max_tokens": 0}, {"version": "not-semver"},
    ])
    def test_validate_limits_rejects_bad_budgets(self, over):
        manifest = AgentManifest(**{**self.BASE, **over})
        with pytest.raises(ValueError):
            manifest.validate()

    @pytest.mark.parametrize("over", [{"agent_id": ""}, {"version": ""},
                                      {"purpose": ""}])
    def test_validate_rejects_missing_identity(self, over):
        manifest = AgentManifest(**{**self.BASE, **over})
        with pytest.raises(ValueError):
            manifest.validate()

    def test_lifecycle_forward_only(self):
        if not LIFECYCLE_STATES:
            pytest.skip("LIFECYCLE_STATES not exported")
        m = AgentManifest(**self.BASE)  # state='draft'
        assert m.state == "draft"
        m.transition("validated")
        assert m.state == "validated"
        with pytest.raises(AgentStateError):
            m.transition("draft")  # backward move rejected
        with pytest.raises(AgentStateError):
            m.transition("bogus")

    def test_deprecated_is_terminal(self):
        m = AgentManifest(**self.BASE)
        for target in ("validated", "sandbox_tested", "reviewed", "enabled",
                       "monitored"):
            m.transition(target)
        m.transition("deprecated")
        with pytest.raises(AgentStateError):
            m.transition("enabled")

    def test_approval_required_tool_must_exist(self):
        manifest = AgentManifest(**{**self.BASE,
                                    "requires_approval_for": ("ghost.tool",)})
        with pytest.raises(ValueError):
            manifest.validate()

    def test_known_tools_satisfy_approval_requirement(self):
        AgentManifest(**{**self.BASE, "allowed_tools": ("web.search",),
                         "requires_approval_for": ("web.search",)}
                      ).validate()

    def test_manifest_store_round_trip(self, tmp_path):
        if AgentManifestStore is None:
            pytest.skip("AgentManifestStore not landed")
        store = AgentManifestStore(tmp_sqlite_path(tmp_path, "agents.sqlite3"))
        m = AgentManifest(**self.BASE)
        store.save(m)
        got = store.get("researcher", "1.0.0")
        assert got is not None
        assert got.agent_id == "researcher"
        assert got.version == "1.0.0"
        assert got.state == "draft"
        listed = store.list(state="draft")
        assert len(listed) == 1


# ------------------------------------------------------------------ tools


@pytest.mark.skipif(tools_mod is None, reason="v4.agents.tools not landed")
class TestToolRegistry:
    def test_registry_register_and_require(self):
        registry = tools_mod.ToolRegistry()
        spec = registry.register_callable(
            "test.echo", lambda args, ctx: {"echo": args})
        assert registry.get("test.echo") is spec
        assert registry.require("test.echo") is spec
        assert spec.grant().tool_id == "test.echo"
        with pytest.raises(KeyError):
            registry.require("missing.tool")

    def test_builtin_registry_has_web_search(self):
        if not hasattr(tools_mod, "builtin_registry"):
            pytest.skip("builtin_registry not exported")
        reg = tools_mod.builtin_registry()
        ids = reg.ids()
        assert ids, "builtin registry is empty"
        assert "web.search" in ids
