"""InMemoryToolGateway — registry + policy enforcement for tool calls.

This is the *dispatch seam* promised by ``v5.agents.worker``: the worker's
``ToolGateway`` protocol (``invoke(tool_id, params)``) is satisfied by
:class:`BoundToolGateway`, produced via ``gateway.for_caller(...)`` so a
run's identity is bound once instead of passed on every call.

Policy pipeline per ``invoke`` (every step emits an audit event):

1. **Registered** — ``tool_id`` must resolve to a ``ToolSpec``.
2. **Caller** — an authenticated ``ToolCaller`` is required; unattributed
   calls are denied.
3. **Capability** — injected ``capability_check`` callback decides whether
   ``spec.capability`` is available *for this caller* (it may check both
   caller grants and deployment-level availability).
4. **Data-class ceiling** — ``caller.data_class`` must rank at or below
   ``spec.data_class_ceiling`` (contract-level, not callback-delegated).
5. **Scope/authority** — injected ``authz_check`` callback decides whether
   the caller's scope/authority permits this spec+params.
6. **Approval** — when ``spec.requires_approval`` (destructive OR
   ``approval_required``), a non-empty ``approval`` token must be supplied
   and, if ``approval_check`` is injected, validated by it.
7. **Execute** — the injected ``executor`` runs the tool. No real tool
   implementations live here; without an executor, allowed calls raise
   ``ExecutionUnavailable``.

Callback verdict convention (all three checks):
``None`` or ``True`` → allow; ``False`` → deny with a default reason;
``str`` → deny with that reason as the detail.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from ..contracts import DataClass
from .contracts import DATA_CLASS_RANK, SideEffectClass, ToolSpec

SCHEMA_VERSION = "v5.tools.gateway/1"

CheckResult = Any  # None/True allow · False deny (default reason) · str deny (reason)


# --------------------------------------------------------------------- errors

class ToolGatewayError(Exception):
    """Base class for tool-gateway failures."""


class UnknownToolError(ToolGatewayError):
    """``tool_id`` is not registered in the gateway."""


class UnauthenticatedCallerError(ToolGatewayError):
    """``invoke`` was called without a ``ToolCaller``."""


class CapabilityDenied(ToolGatewayError):
    """The required capability is unavailable to this caller."""


class DataClassDenied(ToolGatewayError):
    """Caller's data class exceeds the spec's ceiling."""


class AuthorityDenied(ToolGatewayError):
    """The authz callback denied scope/authority for this call."""


class ApprovalRequired(ToolGatewayError):
    """Spec requires approval but none was supplied."""


class ApprovalDenied(ToolGatewayError):
    """The approval token failed validation (or was absent when required
    and no validator is configured to accept it)."""


class ExecutionUnavailable(ToolGatewayError):
    """Policy passed but no executor is configured for dispatch."""


class GatewayConfigurationError(ToolGatewayError):
    """A dispatch-capable gateway is missing a mandatory policy dependency."""


class AuditUnavailable(ToolGatewayError):
    """An audit event could not be durably recorded before dispatch."""


# ------------------------------------------------------------------ caller/audit

@dataclass(frozen=True)
class ToolCaller:
    """Identity + authority envelope for one tool-invocation principal.

    ``capabilities`` and ``scope`` are *hints for the injected callbacks* —
    the gateway itself does not interpret them; the capability/authz
    callbacks decide what they mean. ``data_class`` IS interpreted by the
    gateway (ceiling check).
    """

    principal_id: str
    capabilities: frozenset[str] = frozenset()
    data_class: DataClass = DataClass.INTERNAL
    scope: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.principal_id, str) or not self.principal_id.strip():
            raise ValueError("principal_id must be a non-empty string")
        object.__setattr__(self, "principal_id", self.principal_id.strip())
        if isinstance(self.capabilities, (set, list, tuple, frozenset)):
            object.__setattr__(
                self, "capabilities", frozenset(str(c) for c in self.capabilities)
            )


@dataclass(frozen=True)
class ToolAuditEvent:
    """One policy decision — emitted for BOTH allows and denies."""

    ts: float
    tool_id: str
    tool_version: str | None
    principal_id: str | None
    decision: str                      # "allow" | "deny"
    reason: str | None = None
    capability: str | None = None
    side_effect: str | None = None
    trace_id: str | None = None


@runtime_checkable
class AuditSink(Protocol):
    """Receives every ``ToolAuditEvent``. Implementations must not raise
    into the dispatch path — sinks are expected to buffer/forward."""

    def emit(self, event: ToolAuditEvent) -> None: ...


class InMemoryAuditSink:
    """Default sink — keeps every event in ``.events`` (test/debug use)."""

    def __init__(self) -> None:
        self.events: list[ToolAuditEvent] = []

    def emit(self, event: ToolAuditEvent) -> None:
        self.events.append(event)


# ------------------------------------------------------------------ gateway

@dataclass(frozen=True)
class _Deny:
    error: type[ToolGatewayError]
    reason: str


def _verdict(result: CheckResult, *, deny_error: type[ToolGatewayError],
             default_reason: str) -> _Deny | None:
    """Map a callback verdict to a denial (or ``None`` = allow)."""
    if result is None or result is True:
        return None
    if isinstance(result, str):
        return _Deny(deny_error, result)
    if result is False:
        return _Deny(deny_error, default_reason)
    # Policy callbacks are a security boundary: only the two explicit
    # allow values above are accepted. Unknown objects must never gain
    # authority through Python truthiness.
    return _Deny(deny_error, default_reason)


class InMemoryToolGateway:
    """Registry + policy evaluator for tool/action calls.

    Parameters
    ----------
    specs:
        Iterable of ``ToolSpec`` (or mappings validated into one).
    capability_check:
        ``Callable[[str, ToolCaller], CheckResult]`` — ``(capability,
        caller)``. Decide whether the capability is available to this
        caller. ``None`` → every capability is allowed (registry-only
        mode; still subject to all other checks).
    authz_check:
        ``Callable[[ToolSpec, ToolCaller, Mapping | None], CheckResult]``
        — scope/authority decision. ``None`` → allowed.
    approval_check:
        ``Callable[[ToolSpec, ToolCaller, Any, Mapping | None],
        CheckResult]`` — validates the supplied approval token. Only
        invoked when ``spec.requires_approval`` AND an approval token was
        supplied. ``None`` → token presence alone is sufficient.
    audit_sink:
        ``AuditSink`` receiving a ``ToolAuditEvent`` per decision.
        Defaults to :class:`InMemoryAuditSink`.
    executor:
        ``Callable[[ToolSpec, ToolCaller, Mapping | None, Any], Any]``
        invoked after all policy checks pass. ``None`` → allowed calls
        raise ``ExecutionUnavailable`` (registry+policy only).
    """

    def __init__(
        self,
        specs: Any = (),
        *,
        capability_check: Callable[..., CheckResult] | None = None,
        authz_check: Callable[..., CheckResult] | None = None,
        approval_check: Callable[..., CheckResult] | None = None,
        audit_sink: AuditSink | None = None,
        executor: Callable[..., Any] | None = None,
        strict_policy: bool = False,
    ) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._capability_check = capability_check
        self._authz_check = authz_check
        self._approval_check = approval_check
        self._audit = audit_sink if audit_sink is not None else InMemoryAuditSink()
        self._executor = executor
        self._strict_policy = bool(strict_policy)
        if self._strict_policy:
            missing = []
            if capability_check is None:
                missing.append("capability_check")
            if authz_check is None:
                missing.append("authz_check")
            if audit_sink is None or isinstance(audit_sink, InMemoryAuditSink):
                missing.append("durable audit_sink")
            if missing:
                raise GatewayConfigurationError(
                    "strict tool gateway requires " + ", ".join(missing)
                )
        for spec in specs or ():
            self.register(spec)

    # ------------------------------------------------------------ registry

    @property
    def audit_sink(self) -> AuditSink:
        return self._audit

    def register(self, spec: ToolSpec | Mapping[str, Any]) -> ToolSpec:
        if not isinstance(spec, ToolSpec):
            spec = ToolSpec.model_validate(spec)
        if self._strict_policy and spec.requires_approval and self._approval_check is None:
            raise GatewayConfigurationError(
                f"strict tool gateway requires approval_check for {spec.id!r}"
            )
        if spec.id in self._specs:
            raise ValueError(f"tool id {spec.id!r} already registered")
        self._specs[spec.id] = spec
        return spec

    def get(self, tool_id: str) -> ToolSpec | None:
        return self._specs.get(tool_id)

    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(self._specs.values())

    def __contains__(self, tool_id: str) -> bool:
        return tool_id in self._specs

    # ---------------------------------------------------------------- audit

    def _emit(
        self,
        *,
        tool_id: str,
        decision: str,
        reason: str | None,
        caller: ToolCaller | None,
        spec: ToolSpec | None,
        trace_id: str | None,
    ) -> None:
        event = ToolAuditEvent(
            ts=time.time(),
            tool_id=tool_id,
            tool_version=spec.version if spec else None,
            principal_id=caller.principal_id if caller else None,
            decision=decision,
            reason=reason,
            capability=spec.capability if spec else None,
            side_effect=spec.side_effect.value if spec else None,
            trace_id=trace_id,
        )
        try:
            self._audit.emit(event)
        except Exception as exc:
            # In strict mode, an unrecorded allow must never reach execution.
            if self._strict_policy:
                raise AuditUnavailable("tool audit sink failed") from exc
            # Non-strict registry/test mode retains the historical behavior.
            pass

    # --------------------------------------------------------------- policy

    def _evaluate(
        self,
        spec: ToolSpec,
        caller: ToolCaller,
        params: Mapping[str, Any] | None,
        approval: Any,
    ) -> _Deny | None:
        """Run checks 3–6. Returns a denial or ``None`` (allowed)."""
        if self._capability_check is not None:
            deny = _verdict(
                self._capability_check(spec.capability, caller),
                deny_error=CapabilityDenied,
                default_reason=(
                    f"capability {spec.capability!r} not available "
                    f"to {caller.principal_id!r}"
                ),
            )
            if deny:
                return deny

        caller_rank = DATA_CLASS_RANK.get(caller.data_class, -1)
        ceiling_rank = DATA_CLASS_RANK.get(spec.data_class_ceiling, -1)
        if caller_rank > ceiling_rank:
            return _Deny(
                DataClassDenied,
                f"caller data_class {caller.data_class.value!r} exceeds "
                f"tool ceiling {spec.data_class_ceiling.value!r} "
                f"for {spec.id!r}",
            )

        if self._authz_check is not None:
            deny = _verdict(
                self._authz_check(spec, caller, params),
                deny_error=AuthorityDenied,
                default_reason=(
                    f"scope/authority denied for tool {spec.id!r} "
                    f"(principal {caller.principal_id!r})"
                ),
            )
            if deny:
                return deny

        if spec.requires_approval:
            if approval is None or (
                isinstance(approval, str) and not approval.strip()
            ):
                return _Deny(
                    ApprovalRequired,
                    f"tool {spec.id!r} requires an approval token "
                    f"(side_effect={spec.side_effect.value}, "
                    f"approval_required={spec.approval_required})",
                )
            if self._approval_check is not None:
                deny = _verdict(
                    self._approval_check(spec, caller, approval, params),
                    deny_error=ApprovalDenied,
                    default_reason=(
                        f"approval token rejected for tool {spec.id!r} "
                        f"(principal {caller.principal_id!r})"
                    ),
                )
                if deny:
                    return deny

        return None

    # ----------------------------------------------------------------- invoke

    def invoke(
        self,
        tool_id: str,
        params: Mapping[str, Any] | None = None,
        *,
        caller: ToolCaller | None = None,
        approval: Any = None,
        trace_id: str | None = None,
    ) -> Any:
        """Policy-evaluate and dispatch one tool call.

        Signature is a superset of the ``v5.agents.worker.ToolGateway``
        protocol — the extra keyword-only args carry identity/approval.
        Prefer :meth:`for_caller` to bind those once per run.
        """
        if not isinstance(tool_id, str) or not tool_id.strip():
            raise ToolGatewayError("tool_id must be a non-empty string")
        tool_id = tool_id.strip()
        trace_id = trace_id or uuid.uuid4().hex[:16]

        spec = self._specs.get(tool_id)
        if spec is None:
            self._emit(
                tool_id=tool_id, decision="deny",
                reason="tool not registered", caller=caller, spec=None,
                trace_id=trace_id,
            )
            raise UnknownToolError(f"tool {tool_id!r} is not registered")

        if caller is None:
            self._emit(
                tool_id=tool_id, decision="deny",
                reason="unauthenticated caller", caller=None, spec=spec,
                trace_id=trace_id,
            )
            raise UnauthenticatedCallerError(
                f"tool {tool_id!r} requires a ToolCaller"
            )

        deny = self._evaluate(spec, caller, params, approval)
        if deny is not None:
            self._emit(
                tool_id=tool_id, decision="deny", reason=deny.reason,
                caller=caller, spec=spec, trace_id=trace_id,
            )
            raise deny.error(deny.reason)

        if self._executor is None:
            self._emit(
                tool_id=tool_id, decision="deny",
                reason="no executor configured", caller=caller, spec=spec,
                trace_id=trace_id,
            )
            raise ExecutionUnavailable(
                f"tool {tool_id!r} passed policy but no executor is configured"
            )

        self._emit(
            tool_id=tool_id, decision="allow", reason=None,
            caller=caller, spec=spec, trace_id=trace_id,
        )
        return self._executor(spec, caller, params, approval)

    # ------------------------------------------------------------- binding

    def for_caller(
        self,
        caller: ToolCaller,
        *,
        approval: Any = None,
        trace_id: str | None = None,
    ) -> "BoundToolGateway":
        """Bind identity (+ optional approval) for repeated invokes.

        The returned object satisfies the ``v5.agents.worker.ToolGateway``
        protocol exactly: ``invoke(tool_id, params) -> Any``.
        """
        return BoundToolGateway(self, caller, approval=approval, trace_id=trace_id)


class BoundToolGateway:
    """Per-principal ``ToolGateway`` view — satisfies the worker protocol.

    Every ``invoke`` delegates to the parent gateway with the bound
    ``ToolCaller``/``approval``/``trace_id``; all policy checks and audit
    events are identical to calling ``gateway.invoke`` directly.
    """

    def __init__(
        self,
        gateway: InMemoryToolGateway,
        caller: ToolCaller,
        *,
        approval: Any = None,
        trace_id: str | None = None,
    ) -> None:
        self._gateway = gateway
        self._caller = caller
        self._approval = approval
        self._trace_id = trace_id

    @property
    def caller(self) -> ToolCaller:
        return self._caller

    def invoke(
        self,
        tool_id: str,
        params: Mapping[str, Any] | None = None,
    ) -> Any:
        return self._gateway.invoke(
            tool_id,
            params,
            caller=self._caller,
            approval=self._approval,
            trace_id=self._trace_id,
        )


__all__ = [
    "SCHEMA_VERSION",
    "ApprovalDenied",
    "ApprovalRequired",
    "AuditSink",
    "AuditUnavailable",
    "AuthorityDenied",
    "BoundToolGateway",
    "CapabilityDenied",
    "DataClassDenied",
    "ExecutionUnavailable",
    "GatewayConfigurationError",
    "InMemoryAuditSink",
    "InMemoryToolGateway",
    "ToolAuditEvent",
    "ToolCaller",
    "ToolGatewayError",
    "UnauthenticatedCallerError",
    "UnknownToolError",
]
