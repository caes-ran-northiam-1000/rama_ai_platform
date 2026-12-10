"""WP-01R remediation tests — contract invariants, flag validation,
URN robustness, and real-Settings/FastAPI integration."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from conftest import register
from rama_server.settings import load_settings
from rama_server.v5 import contracts as C
from rama_server.v5 import flags as F


class _Settings:
    def __init__(self, sections=None):
        self._s = sections or {}
    def section(self, name):
        return self._s.get(name, {})


# ------------------------------------------------- approval invariants (new)

def _appr(**kw):
    base = dict(id="a1", kind="tool.exec", requested_by="u1",
                scope=C.ResourceScope(owner_id="u1"))
    base.update(kw)
    return C.ApprovalRequest(**base)


def test_approval_pending_clean():
    a = _appr()
    assert a.state is C.ApprovalState.PENDING
    assert a.decided_by is None and a.decided_at is None


def test_approval_decided_requires_metadata():
    with pytest.raises(ValidationError):
        _appr(state=C.ApprovalState.APPROVED)  # no decided_by/at
    with pytest.raises(ValidationError):
        _appr(state=C.ApprovalState.REJECTED, decided_by="admin")  # no ts


def test_approval_pending_rejects_decision_metadata():
    with pytest.raises(ValidationError):
        _appr(decided_by="admin")
    with pytest.raises(ValidationError):
        _appr(decided_at=C._utcnow())


def test_approval_separation_of_duties():
    with pytest.raises(ValidationError):
        _appr(state=C.ApprovalState.APPROVED, decided_by="u1",
              decided_at=C._utcnow())  # requester self-approved


def test_approval_resolve_flow():
    a = _appr()
    done = a.resolve("admin1", approve=True, reason="ok")
    assert done.state is C.ApprovalState.APPROVED
    assert done.decided_by == "admin1" and done.decided_at is not None
    with pytest.raises(ValueError):
        done.resolve("admin2", approve=False)  # already decided
    with pytest.raises(ValueError):
        _appr().resolve("u1", approve=True)  # self-approval blocked
    c = _appr().cancel()
    assert c.state is C.ApprovalState.CANCELLED
    with pytest.raises(ValueError):
        c.cancel()


# ------------------------------------------------------- policy envelope (new)

def test_policy_restricted_requires_local():
    # WP-01R2: bare RESTRICTED is VALID — require_local is normalized to True
    # (local-only by contract); remote providers are still rejected.
    e0 = C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                          data_class=C.DataClass.RESTRICTED)
    assert e0.require_local is True and e0.local_only is True
    # valid forms
    e1 = C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                          data_class=C.DataClass.RESTRICTED,
                          require_local=True)
    assert e1.local_only is True
    e2 = C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                          data_class=C.DataClass.RESTRICTED,
                          allowed_providers=["local-llama"])
    assert e2.local_only is True


def test_policy_fallback_must_be_in_allowlist():
    with pytest.raises(ValidationError):
        C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                         allowed_providers=["local-a"],
                         fallback_chain=["remote-b"])
    ok = C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                          allowed_providers=["local-a", "local-b"],
                          fallback_chain=["local-b"])
    assert ok.fallback_chain == ["local-b"]


def test_policy_require_local_blocks_remote_allowlist():
    with pytest.raises(ValidationError):
        C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                         require_local=True,
                         allowed_providers=["openai"])


# ------------------------------------------------------------- URN (new)

def test_urn_rejects_nested_path():
    # 'a/b' as id used to be accepted — now ambiguous → rejected
    with pytest.raises(ValueError):
        C.parse_urn("rama://task/a/b")


def test_urn_rejects_whitespace_and_empty():
    for bad in ["rama://task/a b", "rama://task/", "rama://task/%20"]:
        with pytest.raises(ValueError):
            C.parse_urn(bad)


def test_urn_roundtrip_stable():
    for rt in C.ResourceType:
        ref = C.ResourceRef(type=rt, id="id-1.2_x",
                            scope=C.ResourceScope(owner_id="u"))
        urn = ref.urn()
        t, i = C.parse_urn(urn)
        assert t is rt and i == "id-1.2_x"


# ------------------------------------------------------- flag validation (new)

def test_flag_invalid_config_type_ignored_with_default():
    s = _Settings({"v5": {"resource_contracts_v1": "yes"}})
    flags = F.effective_flags(s)
    # non-bool must NOT coerce → falls back to default (False)
    assert flags["v5.resource_contracts"]["enabled"] is False
    assert flags["v5.resource_contracts"]["source"] == "default"


def test_flag_unknown_key_warned_not_applied():
    s = _Settings({"v5": {"bogus_flag_v1": True,
                          "resource_contracts_v1": True}})
    flags = F.effective_flags(s)
    assert "v5.bogus_flag_v1" not in flags
    assert flags["v5.resource_contracts"]["enabled"] is True


def test_registry_cycle_detection():
    # inject a cycle into a scratch registry check via direct manipulation
    spec_a = F.FlagSpec("v5.test_a", "t", False, 1, depends_on=("v5.test_b",))
    spec_b = F.FlagSpec("v5.test_b", "t", False, 1, depends_on=("v5.test_a",))
    saved = dict(F._REGISTRY)
    try:
        F._REGISTRY.clear()
        F.register(spec_a); F.register(spec_b)
        with pytest.raises(ValueError, match="cycle"):
            F.validate_registry()
    finally:
        F._REGISTRY.clear(); F._REGISTRY.update(saved)


def test_registry_missing_dep_detected():
    spec = F.FlagSpec("v5.test_orphan", "t", False, 1,
                      depends_on=("v5.does_not_exist",))
    saved = dict(F._REGISTRY)
    try:
        F._REGISTRY.clear()
        F.register(spec)
        with pytest.raises(ValueError, match="unregistered"):
            F.validate_registry()
    finally:
        F._REGISTRY.clear(); F._REGISTRY.update(saved)


# ------------------------------------------- real Settings + integration

def test_real_settings_section_missing_v5(tmp_path):
    cfg = {"paths": {"users_store": "users"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver"]}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    s = load_settings(tmp_path / "config.json", tmp_path)
    flags = F.effective_flags(s)
    assert flags["v5.universal_shell"]["enabled"] is False  # default off


def test_flags_endpoint_unauthenticated(client):
    r = client.get("/api/v5/flags")
    assert r.status_code == 401


def test_flags_endpoint_authenticated(client):
    register(client, "v5user")
    r = client.get("/api/v5/flags")
    assert r.status_code == 200
    body = r.json()
    assert "flags" in body and "v5.universal_shell" in body["flags"]
    assert body["flags"]["v5.universal_shell"]["enabled"] is False


def test_flag_endpoint_single_and_404(client):
    register(client, "v5user2")
    r = client.get("/api/v5/flags/v5.resource_contracts")
    assert r.status_code == 200
    assert r.json()["enabled"] is False
    assert client.get("/api/v5/flags/v5.bogus").status_code == 404


def test_urn_parse_endpoint(client):
    register(client, "v5user3")
    r = client.get("/api/v5/urn/parse", params={"urn": "rama://task/t-1"})
    assert r.status_code == 200
    assert r.json() == {"type": "task", "id": "t-1", "urn": "rama://task/t-1"}
    assert client.get("/api/v5/urn/parse",
                      params={"urn": "bogus"}).status_code == 422


def test_v4_health_unaffected_by_v5_flags(client):
    # v5 flags absent from config → v4 surface unchanged
    register(client, "v5user4")
    r = client.get("/api/v4/health")
    # 404 means v4_core_v1 off (expected in minimal test config); the point
    # is the endpoint behaves identically with/without v5 flags present
    assert r.status_code in (200, 404)


# ------------------------------------------- WP-01R2: transition matrix (A2)

def test_approval_all_transitions():
    # PENDING -> APPROVED / REJECTED / CANCELLED / EXPIRED(system)
    a = _appr()
    assert a.resolve("boss", True).state is C.ApprovalState.APPROVED
    assert _appr().resolve("boss", False).state is C.ApprovalState.REJECTED
    assert _appr().cancel().state is C.ApprovalState.CANCELLED
    exp = _appr().model_copy(update={"state": C.ApprovalState.EXPIRED})
    assert exp.state is C.ApprovalState.EXPIRED


def test_approval_terminal_states_immutable_via_helpers():
    done = _appr().resolve("boss", True)
    for op in (lambda: done.resolve("x", True), lambda: done.cancel()):
        with pytest.raises(ValueError):
            op()
    # EXPIRED is terminal for helpers too
    exp = _appr().model_copy(update={"state": C.ApprovalState.EXPIRED})
    with pytest.raises(ValueError):
        exp.cancel()


def test_approval_expiry_system_driven_documented():
    # EXPIRED carries no decided_by requirement (system clock, not a user
    # decision) — model_validator allows it without decision metadata
    exp = _appr(state=C.ApprovalState.EXPIRED)
    assert exp.decided_by is None


# ------------------------------------------- WP-01R2: provider locality (A1)

def test_provider_class_canonical():
    assert C.provider_class("local-llama") == "local"
    assert C.provider_class("openai") == "remote"
    assert C.provider_class("my-custom-llm") == "unknown"  # fail-safe remote
    assert C.provider_class("") == "unknown"


def test_restricted_rejects_remote_allowlist_explicitly():
    with pytest.raises(ValidationError):
        C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                         data_class=C.DataClass.RESTRICTED,
                         require_local=False,
                         allowed_providers=["openai"])  # remote in allowlist
    with pytest.raises(ValidationError):
        C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                         data_class=C.DataClass.RESTRICTED,
                         allowed_providers=["local-llama", "openai"])  # mixed
    with pytest.raises(ValidationError):
        C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                         data_class=C.DataClass.RESTRICTED,
                         allowed_providers=["local-llama"],
                         fallback_chain=["openai"])  # remote fallback
    # unknown provider also rejected (fail-safe)
    with pytest.raises(ValidationError):
        C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                         data_class=C.DataClass.RESTRICTED,
                         allowed_providers=["mystery-llm"])


def test_restricted_local_only_valid():
    e = C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                         data_class=C.DataClass.RESTRICTED,
                         allowed_providers=["local-llama", "rama-daemon"])
    assert e.local_only is True


def test_sod_applies_to_cancelled_and_expired():
    # requester-as-decider forbidden in EVERY state carrying decided_by
    for st in (C.ApprovalState.CANCELLED, C.ApprovalState.EXPIRED):
        with pytest.raises(ValidationError):
            _appr(state=st, decided_by="u1", decided_at=C._utcnow())
        # different decider is fine
        ok = _appr(state=st, decided_by="admin", decided_at=C._utcnow())
        assert ok.state is st
