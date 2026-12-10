"""v4 agents package — bounded, versioned agent framework (L0-L2).

Modules:
- ``manifest``  — AgentManifest load/validate/lifecycle + sqlite store
- ``policy``    — deny-by-default tool authorization + approval tokens
- ``tools``     — pluggable registered-callable tool registry + builtins
- ``runtime``   — AgentRunner bounded execution + run records + events
- ``isolation`` — capability-scoped execution contexts (deny ambient access)
- ``sandbox``   — ToolSandbox guarded execution + SandboxRunner executor adapter
- ``evaluator`` — AgentEvaluator post-run eval suite + eval_json persistence
- ``_contracts``— compat shim for ``rama_server.v4.contracts`` (parallel work)
"""
from .manifest import (
    AgentManifest,
    AgentManifestStore,
    AgentStateError,
    LIFECYCLE_STATES,
    load_manifest,
)
from .policy import (
    ApprovalToken,
    PolicyDecision,
    ToolGrant,
    authorize_tool_call,
    evaluate_tool_call,
    verify_approval,
)
from .tools import ToolRegistry, ToolSpec, builtin_registry, knowledge_search_tool, web_search_tool
from .runtime import AgentRunner, AgentRunResult, RunContext, RUNNABLE_STATES
from .isolation import (
    CapabilityProfile,
    IsolationContext,
    IsolationViolation,
)
from .sandbox import (
    SandboxConfig,
    SandboxReport,
    SandboxRunner,
    SandboxTimeout,
    SandboxViolation,
    ToolSandbox,
)
from .evaluator import (
    AgentEvaluator,
    EvalCheck,
    EvalReport,
    ensure_eval_column,
    read_eval,
    validate_output_schema,
    write_eval,
)

__all__ = [
    "AgentManifest", "AgentManifestStore", "AgentStateError",
    "LIFECYCLE_STATES", "load_manifest",
    "ApprovalToken", "PolicyDecision", "ToolGrant",
    "authorize_tool_call", "evaluate_tool_call", "verify_approval",
    "ToolRegistry", "ToolSpec", "builtin_registry",
    "knowledge_search_tool", "web_search_tool",
    "AgentRunner", "AgentRunResult", "RunContext", "RUNNABLE_STATES",
    "CapabilityProfile", "IsolationContext", "IsolationViolation",
    "SandboxConfig", "SandboxReport", "SandboxRunner", "SandboxTimeout",
    "SandboxViolation", "ToolSandbox",
    "AgentEvaluator", "EvalCheck", "EvalReport",
    "ensure_eval_column", "read_eval", "validate_output_schema", "write_eval",
]
