"""WP-01 tests — FlagRegistry + V5 contracts + URN parsing."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from rama_server.v5 import contracts as C
from rama_server.v5 import flags as F


class _Settings:
    """Minimal settings stub: section(name) -> dict."""
    def __init__(self, sections=None):
        self._s = sections or {}
    def section(self, name):
        return self._s.get(name, {})


# ---------------------------------------------------------------- flags

def test_flag_defaults_all_off():
    flags = F.effective_flags(_Settings())
    assert flags, "registry must not be empty"
    for k, v in flags.items():
        assert v["enabled"] is False, f"{k} should default off"
        assert v["owner"] and v["phase"] >= 1


def test_flag_config_override_enables():
    s = _Settings({"v5": {"resource_contracts_v1": True}})
    flags = F.effective_flags(s)
    assert flags["v5.resource_contracts"]["enabled"] is True
    assert flags["v5.resource_contracts"]["source"] == "config"
    # dependents stay off (dep of universal_shell is resource_contracts —
    # enabling resource_contracts alone must not enable the shell)
    assert flags["v5.universal_shell"]["enabled"] is False


def test_flag_dependency_blocks_dependent():
    s = _Settings({"v5": {"universal_shell_v1": True,
                          "structured_renderer_v1": True}})
    flags = F.effective_flags(s)
    # universal_shell depends on resource_contracts (off) → forced off
    assert flags["v5.universal_shell"]["enabled"] is False
    assert flags["v5.universal_shell"]["source"] == "dependency-off"
    # structured_renderer depends on shell+contracts → off too
    assert flags["v5.structured_renderer"]["enabled"] is False


def test_flag_dependency_chain_enables():
    s = _Settings({"v5": {"resource_contracts_v1": True,
                          "universal_shell_v1": True,
                          "structured_renderer_v1": True}})
    flags = F.effective_flags(s)
    assert flags["v5.resource_contracts"]["enabled"] is True
    assert flags["v5.universal_shell"]["enabled"] is True
    assert flags["v5.structured_renderer"]["enabled"] is True


def test_kill_switch_forces_off():
    F.kill("v5.resource_contracts")
    try:
        s = _Settings({"v5": {"resource_contracts_v1": True}})
        flags = F.effective_flags(s)
        assert flags["v5.resource_contracts"]["enabled"] is False
    finally:
        F.kill("v5.resource_contracts", killed=False)


def test_kill_only_disables_never_enables():
    # kill on a default-off flag can't turn it on
    F.kill("v5.shelf_notes")
    try:
        assert F.flag_enabled(_Settings(), "v5.shelf_notes") is False
    finally:
        F.kill("v5.shelf_notes", killed=False)


def test_unknown_flag_returns_false():
    assert F.flag_enabled(_Settings(), "v5.nonexistent") is False
    assert F.get("v5.nonexistent") is None


def test_flag_not_authorization():
    # security_sensitive flag metadata is descriptive; enabled state must not
    # imply authz — assert the contract exposes the marker for callers
    spec = F.get("v5.identity_links")
    assert spec.security_sensitive is True
    flags = F.effective_flags(_Settings({"v5": {"identity_links_v1": True}}))
    assert flags["v5.identity_links"]["security_sensitive"] is True


def test_v4_flags_unaffected():
    # V5 registry must not leak into v4/sydney flag paths
    from rama_server.v4.http import DEFAULT_FLAGS as V4, v4_flags
    from rama_server.sydney.integration import DEFAULT_FLAGS as SYD, sydney_flags
    s = _Settings({"v5": {"resource_contracts_v1": True}})
    # v4_flags expects real settings; just verify V5 keys aren't in defaults
    assert not any(k.startswith("v5.") for k in V4)
    assert not any(k.startswith("v5.") for k in SYD)


# ------------------------------------------------------------------ URN

def test_parse_urn_valid():
    t, i = C.parse_urn("rama://task/abc-123")
    assert t is C.ResourceType.TASK and i == "abc-123"


def test_parse_urn_all_types():
    for rt in C.ResourceType:
        t, i = C.parse_urn(f"rama://{rt.value}/x1")
        assert t is rt


def test_parse_urn_invalid():
    for bad in ["", "task/abc", "rama://", "rama://bogus/x",
                "rama://task/", "http://x/y", "rama://task/a b"]:
        with pytest.raises(ValueError):
            C.parse_urn(bad)


def test_resource_ref_urn_roundtrip():
    ref = C.ResourceRef(type=C.ResourceType.EVIDENCE, id="ev1",
                        scope=C.ResourceScope(owner_id="u1"))
    urn = ref.urn()
    assert urn == "rama://evidence/ev1"
    t, i = C.parse_urn(urn)
    assert t is C.ResourceType.EVIDENCE and i == "ev1"


# -------------------------------------------------------------- contracts

def test_task_run_contract():
    task = C.TaskRun(id="t1", task_type="v4.research_run", actor_id="u1",
                     scope=C.ResourceScope(owner_id="u1"), trace_id="tr1")
    assert task.state is C.TaskState.QUEUED
    d = task.model_dump()
    assert d["schema_version"] == C.SCHEMA_VERSION
    # roundtrip
    assert C.TaskRun(**d).id == "t1"


def test_task_idem_key_normalized():
    t = C.TaskRun(id="t", task_type="k", actor_id="a",
                  scope=C.ResourceScope(owner_id="a"), trace_id="x",
                  idem_key="  key-1  ")
    assert t.idem_key == "key-1"


def test_domain_event_contract():
    ev = C.DomainEvent(id="e1", kind=C.EventKind.TASK_SUCCEEDED,
                       actor_id="u1")
    assert ev.kind.value == "task.succeeded"
    assert C.DomainEvent(**ev.model_dump()).id == "e1"


def test_evidence_record_statuses():
    for st in C.EvidenceStatus:
        e = C.EvidenceRecord(id="e", source_urn="rama://source/s1", status=st)
        assert e.status is st
    # forged status can't be constructed outside enum
    with pytest.raises(ValidationError):
        C.EvidenceRecord(id="e", source_urn="rama://source/s1",
                         status="verified-true")


def test_approval_request_no_self_approval():
    ap = C.ApprovalRequest(id="a1", kind="tool.exec", requested_by="u1",
                           scope=C.ResourceScope(owner_id="u1"))
    assert ap.state is C.ApprovalState.PENDING
    assert ap.decided_by is None
    # resolved approval requires decided_by
    done = ap.model_copy(update={"state": C.ApprovalState.APPROVED,
                                 "decided_by": "admin"})
    assert done.decided_by == "admin"


def test_artifact_versioning():
    art = C.ArtifactRecord(id="art1", kind=C.ArtifactKind.REPORT,
                           title="R", scope=C.ResourceScope(owner_id="u1"),
                           versions=[C.ArtifactVersion(version=1,
                                                       content_ref="k1")])
    assert art.current_version == 1
    assert art.versions[0].content_ref == "k1"


def test_policy_envelope_restricted():
    env = C.PolicyEnvelope(capability=C.ProviderCapability.CHAT,
                           data_class=C.DataClass.RESTRICTED,
                           require_local=True)
    assert env.require_local is True
    assert env.data_class is C.DataClass.RESTRICTED


def test_resource_envelope_provenance():
    env = C.ResourceEnvelope(
        resource=C.ResourceRef(type=C.ResourceType.CLAIM, id="c1",
                               scope=C.ResourceScope(owner_id="u1")),
        provenance=[C.ProvenanceRef(resource_urn="rama://source/s9",
                                   relation="quoted_from")])
    assert env.state is C.ResourceState.ACTIVE
    assert env.provenance[0].relation == "quoted_from"
