"""V5 tool/action gateway (Part-6) — registry + policy only.

Declares ``ToolSpec`` contracts and ``InMemoryToolGateway`` dispatch-policy
evaluation. No real tool implementations: the gateway enforces
registration, capability, data-class ceiling, scope/authority and
approval gates, emits audit events, then delegates to an injected
executor. Satisfies the ``v5.agents.worker.ToolGateway`` port via
``for_caller``/``BoundToolGateway``.
"""
from .contracts import (
    DATA_CLASS_RANK,
    SCHEMA_VERSION as CONTRACTS_SCHEMA_VERSION,
    SideEffectClass,
    ToolSpec,
)
from .gateway import (
    SCHEMA_VERSION,
    ApprovalDenied,
    ApprovalRequired,
    AuditSink,
    AuditUnavailable,
    AuthorityDenied,
    BoundToolGateway,
    CapabilityDenied,
    DataClassDenied,
    ExecutionUnavailable,
    GatewayConfigurationError,
    InMemoryAuditSink,
    InMemoryToolGateway,
    ToolAuditEvent,
    ToolCaller,
    ToolGatewayError,
    UnauthenticatedCallerError,
    UnknownToolError,
)

from .real_tools import (
    KNOWLEDGE_READ,
    REAL_TOOL_SPECS,
    SESSION_CAPABILITIES,
    TOOL_GATEWAY_FLAG,
    ToolExecutionError,
    ToolServiceBundle,
    bind_for_principal,
    build_tool_gateway,
    caller_from_principal,
    capability_check,
    make_executor,
    v4_approval_check,
)

__all__ = [
    "CONTRACTS_SCHEMA_VERSION",
    "DATA_CLASS_RANK",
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
    "KNOWLEDGE_READ",
    "REAL_TOOL_SPECS",
    "SESSION_CAPABILITIES",
    "SideEffectClass",
    "TOOL_GATEWAY_FLAG",
    "ToolExecutionError",
    "ToolServiceBundle",
    "ToolAuditEvent",
    "ToolCaller",
    "ToolGatewayError",
    "ToolSpec",
    "UnauthenticatedCallerError",
    "UnknownToolError",
    "bind_for_principal",
    "build_tool_gateway",
    "caller_from_principal",
    "capability_check",
    "make_executor",
    "v4_approval_check",
]
