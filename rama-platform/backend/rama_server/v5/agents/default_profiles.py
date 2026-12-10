"""In-code default agent profiles for the V5 catalog.

These profiles declare ONLY capabilities that exist in the shipped V5
backend today:

- ``research.retrieve`` / ``research.synthesize`` —
  ``v5.research`` (mission runner + synthesis pipeline)
- ``engineering.inspect`` — ``v5.eng.repo_intel`` (repo analysis)
- ``engineering.patch.propose`` — ``v5.eng.patches`` patch *proposal* and
  review-request lifecycle (``create_patch``/``submit_for_review``).
  There is deliberately NO ``engineering.patch.apply`` /
  ``engineering.merge`` / ``engineering.deploy`` capability: applying a
  patch is a separate gated action in ``PatchStore.apply`` and must not
  be delegable to an agent profile.
- ``knowledge.search`` — the platform knowledge/search surface.

``tool_ids`` must name *dispatchable* tool ids — the real read tools
registered in ``v5.tools.real_tools.REAL_TOOL_SPECS``
(``knowledge.search`` / ``source.get`` / ``context.retrieve``). The
``research.*`` / ``engineering.*`` tags are capability declarations only;
they are never gateway tool ids. Do not add capability tags here for
unshipped subsystems — a profile is a promise the dispatcher will be
asked to keep.
"""
from __future__ import annotations

from .profiles import AgentProfile

SCHEMA_VERSION = "v5.agents.default_profiles/1"

# Canonical capability tags (dotted ``domain.action`` form).
CAP_RESEARCH_RETRIEVE = "research.retrieve"
CAP_RESEARCH_SYNTHESIZE = "research.synthesize"
CAP_ENGINEERING_INSPECT = "engineering.inspect"
CAP_ENGINEERING_PATCH_PROPOSE = "engineering.patch.propose"
CAP_KNOWLEDGE_SEARCH = "knowledge.search"

# Dispatchable tool ids — MUST match ``v5.tools.real_tools.REAL_TOOL_SPECS``.
# Read-only retrieval surface shared by the researcher/validator profiles.
TOOL_IDS_RETRIEVAL = frozenset(
    {"knowledge.search", "source.get", "context.retrieve"}
)

# Capabilities that must NEVER appear on a profile: they name actions the
# V5 backend gates behind approvals or does not expose to agents at all.
FORBIDDEN_CAPABILITIES = frozenset(
    {
        "engineering.patch.apply",
        "engineering.merge",
        "engineering.deploy",
        "engineering.push",
        "shell.execute",
        "filesystem.write",
        "network.fetch",
    }
)

RESEARCHER = AgentProfile(
    agent_type="researcher",
    version="1.0.0",
    description=(
        "Read-only research agent: retrieves corpus/knowledge evidence "
        "and synthesizes bounded findings. Cannot mutate sources, apply "
        "patches, or act on the engineering surface."
    ),
    capabilities=frozenset(
        {
            CAP_RESEARCH_RETRIEVE,
            CAP_RESEARCH_SYNTHESIZE,
            CAP_KNOWLEDGE_SEARCH,
        }
    ),
    tool_ids=TOOL_IDS_RETRIEVAL,
    max_parallel_tasks=2,
    max_delegation_depth=1,
    max_child_agents=2,
    supports_checkpointing=False,
    supports_cancellation=True,
    requires_human_review=False,
)

ENGINEER = AgentProfile(
    agent_type="engineering",
    version="1.0.0",
    description=(
        "Engineering-analysis agent: inspects registered repositories and "
        "proposes patches for review. Proposals only — apply/merge/deploy "
        "stay behind the gated PatchStore.apply path and human approval."
    ),
    capabilities=frozenset(
        {
            CAP_ENGINEERING_INSPECT,
            CAP_ENGINEERING_PATCH_PROPOSE,
            CAP_KNOWLEDGE_SEARCH,
        }
    ),
    # Only ``knowledge.search`` is a real registered tool today; the
    # engineering.* capability tags have no dispatchable tool ids yet.
    tool_ids=frozenset({"knowledge.search"}),
    max_parallel_tasks=1,
    max_delegation_depth=0,
    max_child_agents=0,
    supports_checkpointing=False,
    supports_cancellation=True,
    requires_human_review=True,
)

VALIDATOR = AgentProfile(
    agent_type="validator",
    version="1.0.0",
    description=(
        "Read-only validation agent: cross-checks claims and outputs "
        "against retrievable evidence. Produces verdicts, never edits."
    ),
    capabilities=frozenset(
        {
            CAP_RESEARCH_RETRIEVE,
            CAP_KNOWLEDGE_SEARCH,
        }
    ),
    tool_ids=TOOL_IDS_RETRIEVAL,
    max_parallel_tasks=1,
    max_delegation_depth=0,
    max_child_agents=0,
    supports_checkpointing=False,
    supports_cancellation=True,
    requires_human_review=False,
)

ORCHESTRATOR = AgentProfile(
    agent_type="orchestrator",
    version="1.0.0",
    description=(
        "Parent agent: consumes validated child handoffs from its task "
        "inbox and synthesizes them into a bounded result. No tool "
        "authority — synthesis only, child output stays untrusted until "
        "the existing validation gate accepts it."
    ),
    capabilities=frozenset(),
    tool_ids=frozenset(),
    max_parallel_tasks=1,
    max_delegation_depth=0,
    max_child_agents=4,
    supports_checkpointing=False,
    supports_cancellation=True,
    requires_human_review=False,
)

DEFAULT_PROFILES: tuple[AgentProfile, ...] = (
    RESEARCHER, ENGINEER, VALIDATOR, ORCHESTRATOR)


def iter_default_profiles() -> tuple[AgentProfile, ...]:
    """Return the shipped default profiles (source callable form)."""
    return DEFAULT_PROFILES
