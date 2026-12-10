"""Part-6 tests — V5 tool/action gateway (registry + policy only).

Covers: unregistered-tool denial, capability denial, scope/authority
denial, destructive-without-approval denial, approval-validation hook,
data-class ceiling, unauthenticated caller, read-tool allow path, audit
events on every decision, and compatibility with the
``v5.agents.worker.ToolGateway`` protocol via ``BoundToolGateway``.
"""
from __future__ import annotations

import pytest

from rama_server.v5.contracts import DataClass
from rama_server.v5.tools import (
    ApprovalDenied,
    ApprovalRequired,
    AuthorityDenied,
    BoundToolGateway,
    CapabilityDenied,
    DataClassDenied,
    ExecutionUnavailable,
    GatewayConfigurationError,
    AuditUnavailable,
    InMemoryAuditSink,
    InMemoryToolGateway,
    SideEffectClass,
    ToolCaller,
    ToolGatewayError,
    ToolSpec,
    UnauthenticatedCallerError,
    UnknownToolError,
)
from rama_server.v5.agents.worker import ToolGateway as WorkerToolGateway


def _spec(**kw) -> ToolSpec:
    base = dict(
        id="kb.search",
        version="1",
        capability="kb.read",
        data_class_ceiling=DataClass.INTERNAL,
        side_effect=SideEffectClass.READ,
    )
    base.update(kw)
    return ToolSpec(**base)


def _caller(**kw) -> ToolCaller:
    base = dict(principal_id="user-1", capabilities=frozenset({"kb.read"}))
    base.update(kw)
    return ToolCaller(**base)


def _executor(spec, caller, params, approval):
    return {"tool": spec.id, "caller": caller.principal_id,
            "params": dict(params or {}), "approval": approval}


def _gw(specs, **kw) -> InMemoryToolGateway:
    kw.setdefault("executor", _executor)
    return InMemoryToolGateway(specs, **kw)


# ---------------------------------------------------------------- registry

def test_unregistered_tool_denied_and_audited():
    sink = InMemoryAuditSink()
    gw = _gw([_spec()], audit_sink=sink)
    with pytest.raises(UnknownToolError):
        gw.invoke("nope.missing", caller=_caller())
    assert sink.events[-1].decision == "deny"
    assert "not registered" in sink.events[-1].reason


def test_duplicate_registration_rejected():
    gw = _gw([_spec()])
    with pytest.raises(ValueError):
        gw.register(_spec())


def test_spec_id_validation():
    with pytest.raises(Exception):
        ToolSpec(id="Bad ID!", capability="x")


# ------------------------------------------------------------ capability/authz

def test_capability_denied_by_callback():
    sink = InMemoryAuditSink()
    gw = _gw(
        [_spec()],
        capability_check=lambda cap, caller: "capability not deployed",
        audit_sink=sink,
    )
    with pytest.raises(CapabilityDenied, match="not deployed"):
        gw.invoke("kb.search", caller=_caller())
    assert sink.events[-1].decision == "deny"


def test_capability_false_denies_with_default_reason():
    gw = _gw([_spec()], capability_check=lambda cap, caller: False)
    with pytest.raises(CapabilityDenied):
        gw.invoke("kb.search", caller=_caller())


def test_authz_denied_by_callback():
    gw = _gw(
        [_spec()],
        authz_check=lambda spec, caller, params: "scope lacks kb.read",
    )
    with pytest.raises(AuthorityDenied, match="scope lacks"):
        gw.invoke("kb.search", {"q": "x"}, caller=_caller())


def test_unauthenticated_caller_denied():
    gw = _gw([_spec()])
    with pytest.raises(UnauthenticatedCallerError):
        gw.invoke("kb.search")


# --------------------------------------------------------- data class ceiling

def test_data_class_ceiling_denies_restricted_caller():
    gw = _gw([_spec(data_class_ceiling=DataClass.INTERNAL)])
    caller = _caller(data_class=DataClass.RESTRICTED)
    with pytest.raises(DataClassDenied):
        gw.invoke("kb.search", caller=caller)


def test_data_class_within_ceiling_allowed():
    gw = _gw([_spec(data_class_ceiling=DataClass.CONFIDENTIAL)])
    caller = _caller(data_class=DataClass.INTERNAL)
    result = gw.invoke("kb.search", caller=caller)
    assert result["tool"] == "kb.search"


# ------------------------------------------------------------------ approval

def test_destructive_without_approval_denied():
    sink = InMemoryAuditSink()
    gw = _gw(
        [_spec(id="fs.delete", capability="fs.write",
               side_effect=SideEffectClass.DESTRUCTIVE)],
        audit_sink=sink,
    )
    with pytest.raises(ApprovalRequired):
        gw.invoke("fs.delete", caller=_caller(capabilities={"fs.write"}))
    assert sink.events[-1].decision == "deny"


def test_write_with_approval_required_needs_token():
    gw = _gw(
        [_spec(id="ext.post", capability="ext.write",
               side_effect=SideEffectClass.WRITE, approval_required=True)],
    )
    caller = _caller(capabilities={"ext.write"})
    with pytest.raises(ApprovalRequired):
        gw.invoke("ext.post", caller=caller)
    # empty-string token is not an approval
    with pytest.raises(ApprovalRequired):
        gw.invoke("ext.post", caller=caller, approval="   ")
    ok = gw.invoke("ext.post", caller=caller, approval="appr-123")
    assert ok["approval"] == "appr-123"


def test_approval_check_hook_validates_token():
    seen = []

    def check(spec, caller, approval, params):
        seen.append(approval)
        return approval == "good-token" or "bad approval"

    gw = _gw(
        [_spec(id="fs.delete", capability="fs.write",
               side_effect=SideEffectClass.DESTRUCTIVE)],
        approval_check=check,
    )
    caller = _caller(capabilities={"fs.write"})
    with pytest.raises(ApprovalDenied, match="bad approval"):
        gw.invoke("fs.delete", caller=caller, approval="forged")
    assert seen == ["forged"]
    ok = gw.invoke("fs.delete", caller=caller, approval="good-token")
    assert ok["approval"] == "good-token"
    assert seen == ["forged", "good-token"]


def test_destructive_allowed_with_plain_token_no_hook():
    """Without an approval_check, a non-empty token suffices."""
    gw = _gw(
        [_spec(id="fs.delete", capability="fs.write",
               side_effect=SideEffectClass.DESTRUCTIVE)],
    )
    caller = _caller(capabilities={"fs.write"})
    ok = gw.invoke("fs.delete", caller=caller, approval={"id": "appr-9"})
    assert ok["approval"] == {"id": "appr-9"}


# --------------------------------------------------------------- allow path

def test_read_tool_allowed_and_audited():
    sink = InMemoryAuditSink()
    gw = _gw([_spec()], audit_sink=sink)
    result = gw.invoke("kb.search", {"q": "hello"}, caller=_caller())
    assert result["params"] == {"q": "hello"}
    last = sink.events[-1]
    assert last.decision == "allow"
    assert last.tool_id == "kb.search"
    assert last.principal_id == "user-1"
    assert last.capability == "kb.read"
    assert last.side_effect == "read"


def test_no_executor_raises_after_policy_pass():
    gw = InMemoryToolGateway([_spec()])
    with pytest.raises(ExecutionUnavailable):
        gw.invoke("kb.search", caller=_caller())


def test_all_denials_emit_audit():
    sink = InMemoryAuditSink()
    gw = _gw(
        [_spec()],
        capability_check=lambda cap, caller: "nope",
        audit_sink=sink,
    )
    for _ in range(3):
        with pytest.raises(ToolGatewayError):
            gw.invoke("kb.search", caller=_caller())
    assert len(sink.events) == 3
    assert all(e.decision == "deny" for e in sink.events)


# ------------------------------------------------------- worker protocol fit

def test_bound_gateway_satisfies_worker_protocol():
    gw = _gw([_spec()])
    bound = gw.for_caller(_caller())
    assert isinstance(bound, WorkerToolGateway)  # runtime_checkable Protocol
    assert isinstance(bound, BoundToolGateway)
    result = bound.invoke("kb.search", {"q": "hi"})
    assert result["tool"] == "kb.search"


def test_bound_gateway_carries_approval_and_trace():
    sink = InMemoryAuditSink()
    gw = _gw(
        [_spec(id="fs.delete", capability="fs.write",
               side_effect=SideEffectClass.DESTRUCTIVE)],
        audit_sink=sink,
    )
    bound = gw.for_caller(_caller(capabilities={"fs.write"}),
                          approval="appr-1", trace_id="trace-xyz")
    bound.invoke("fs.delete")
    assert sink.events[-1].trace_id == "trace-xyz"
    assert sink.events[-1].decision == "allow"


def test_bound_gateway_denies_unregistered():
    gw = _gw([_spec()])
    bound = gw.for_caller(_caller())
    with pytest.raises(UnknownToolError):
        bound.invoke("ghost.tool")


def test_registry_lookup_helpers():
    gw = _gw([_spec(), _spec(id="kb.fetch", capability="kb.read")])
    assert "kb.search" in gw
    assert gw.get("kb.fetch").capability == "kb.read"
    assert {s.id for s in gw.specs()} == {"kb.search", "kb.fetch"}



# ------------------------------------------------------- strict production mode

class _ExternalAuditSink:
    """Test stand-in for a durable, externally managed audit sink."""

    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)


def test_strict_gateway_requires_capability_authz_and_external_audit():
    sink = _ExternalAuditSink()
    with pytest.raises(GatewayConfigurationError, match="capability_check"):
        InMemoryToolGateway([_spec()], executor=_executor,
                            audit_sink=sink, strict_policy=True)
    with pytest.raises(GatewayConfigurationError, match="authz_check"):
        InMemoryToolGateway([_spec()], executor=_executor,
                            capability_check=lambda *_: True,
                            audit_sink=sink, strict_policy=True)
    with pytest.raises(GatewayConfigurationError, match="durable audit_sink"):
        InMemoryToolGateway(
            [_spec()], executor=_executor,
            capability_check=lambda *_: True,
            authz_check=lambda *_: True,
            audit_sink=InMemoryAuditSink(), strict_policy=True,
        )


def test_strict_gateway_requires_approval_validator_for_gated_specs():
    destructive = _spec(id="fs.delete", side_effect=SideEffectClass.DESTRUCTIVE)
    with pytest.raises(GatewayConfigurationError, match="approval_check"):
        InMemoryToolGateway(
            [destructive], executor=_executor,
            capability_check=lambda *_: True,
            authz_check=lambda *_: True,
            audit_sink=_ExternalAuditSink(),
            strict_policy=True,
        )


def test_strict_gateway_rejects_unknown_truthy_policy_verdict():
    class Truthy:
        def __bool__(self):
            return True

    gw = InMemoryToolGateway(
        [_spec()], executor=_executor,
        capability_check=lambda *_: Truthy(),
        authz_check=lambda *_: True,
        audit_sink=_ExternalAuditSink(),
        strict_policy=True,
    )
    with pytest.raises(CapabilityDenied):
        gw.invoke("kb.search", caller=_caller())


def test_strict_gateway_audit_failure_blocks_executor():
    executed = []

    class BrokenSink:
        def emit(self, event):
            raise OSError("audit backend unavailable")

    gw = InMemoryToolGateway(
        [_spec()], executor=lambda *args: executed.append(args),
        capability_check=lambda *_: True,
        authz_check=lambda *_: True,
        audit_sink=BrokenSink(),
        strict_policy=True,
    )
    with pytest.raises(AuditUnavailable):
        gw.invoke("kb.search", caller=_caller())
    assert executed == []
