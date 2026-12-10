"""V5 FlagRegistry — typed flag metadata over the existing config-section pattern.

ADR-07: keep ``config.json`` sections as storage; this registry is the typed
contract layer on top. Flags gate *feature availability* only — never
authorization. Safe defaults: unknown config keys warn, dependency flags
auto-resolve, kill switches force-off.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("rama.v5.flags")


@dataclass(frozen=True)
class FlagSpec:
    """Typed flag definition. ``key`` uses dotted form (``v5.universal_shell``);
    the config lookup flattens it to the section key ``universal_shell_v1``."""
    key: str
    owner: str
    default: bool
    phase: int
    description: str = ""
    depends_on: tuple[str, ...] = ()
    kill_switch: bool = True
    security_sensitive: bool = False

    @property
    def section(self) -> str:
        """Config section this flag reads from (e.g. 'v5')."""
        return self.key.split(".", 1)[0]

    @property
    def config_key(self) -> str:
        """Key inside the section (e.g. 'universal_shell_v1')."""
        tail = self.key.split(".", 1)[1] if "." in self.key else self.key
        return tail if tail.endswith("_v1") else f"{tail}_v1"


_REGISTRY: dict[str, FlagSpec] = {}


def register(spec: FlagSpec) -> FlagSpec:
    if spec.key in _REGISTRY:
        raise ValueError(f"duplicate flag registration: {spec.key}")
    # Validate dependency references eagerly: every depends_on entry must
    # reference a registered flag OR be resolvable later (forward refs are
    # allowed at register time for import-order independence — validated
    # lazily by validate_registry() before serving).
    if spec.key in spec.depends_on:
        raise ValueError(f"flag {spec.key} cannot depend on itself")
    _REGISTRY[spec.key] = spec
    return spec


def validate_registry() -> None:
    """Validate the full registry: dependency refs exist, no cycles.

    Call at app startup / before serving. Raises ValueError on any violation —
    a broken registry must fail loudly, not silently disable features.
    """
    missing = [(k, d) for k, s in _REGISTRY.items()
               for d in s.depends_on if d not in _REGISTRY]
    if missing:
        raise ValueError(f"flag dependencies reference unregistered flags: {missing}")
    # cycle detection via DFS
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {k: WHITE for k in _REGISTRY}

    def visit(node: str, stack: list[str]) -> None:
        color[node] = GRAY
        stack.append(node)
        for dep in _REGISTRY[node].depends_on:
            if color.get(dep) == GRAY:
                raise ValueError(
                    f"flag dependency cycle: {' -> '.join(stack + [dep])}")
            if color.get(dep) == WHITE:
                visit(dep, stack)
        stack.pop()
        color[node] = BLACK

    for key in _REGISTRY:
        if color[key] == WHITE:
            visit(key, [])


def get(key: str) -> FlagSpec | None:
    return _REGISTRY.get(key)


def all_specs() -> dict[str, FlagSpec]:
    return dict(_REGISTRY)


def _resolve_deps(key: str, seen: set[str] | None = None) -> set[str]:
    seen = seen or set()
    spec = _REGISTRY.get(key)
    if spec is None or key in seen:
        return seen
    seen.add(key)
    for dep in spec.depends_on:
        _resolve_deps(dep, seen)
    return seen


def effective_flags(settings: Any) -> dict[str, dict[str, Any]]:
    """Return effective state for every registered flag.

    Merge order: FlagSpec.default < config section value < kill_switch
    (kill_switch forces False regardless of config — a config value can never
    enable a killed flag). Dependencies that are off force dependents off.
    Unknown keys in config sections are logged (not silently ignored).
    """
    known_config_keys: set[tuple[str, str]] = {
        (s.section, s.config_key) for s in _REGISTRY.values()
    }
    raw_sections: dict[str, dict[str, Any]] = {}
    invalid_config: list[str] = []
    for sec in {s.section for s in _REGISTRY.values()}:
        try:
            val = settings.section(sec)
        except Exception:
            val = {}
        raw_sections[sec] = val if isinstance(val, dict) else {}

    for sec, mapping in raw_sections.items():
        for k, v in mapping.items():
            if (sec, k) not in known_config_keys:
                # Deliberate policy: unknown keys in a V5-owned section are
                # reported loudly (warning) — never silently applied, never
                # fatal (forward-compat with config written for newer builds).
                log.warning("unknown %s flag key in config: %s", sec, k)
            elif not isinstance(v, bool):
                # Invalid type: report explicitly and ignore the value —
                # flag falls back to default. Never coerce truthy strings.
                invalid_config.append(f"{sec}.{k}={v!r} (expected bool)")
                log.error("invalid flag config type: %s.%s=%r — using default",
                          sec, k, v)
    if invalid_config:
        log.error("invalid V5 flag configuration entries: %s",
                  "; ".join(invalid_config))

    out: dict[str, dict[str, Any]] = {}
    for key, spec in _REGISTRY.items():
        cfg_val = raw_sections.get(spec.section, {}).get(spec.config_key)
        enabled = spec.default if not isinstance(cfg_val, bool) else cfg_val
        if spec.kill_switch and _KILLED.get(key):
            enabled = False
        out[key] = {
            "enabled": enabled,
            "default": spec.default,
            "owner": spec.owner,
            "phase": spec.phase,
            "description": spec.description,
            "depends_on": list(spec.depends_on),
            "kill_switch": spec.kill_switch,
            "security_sensitive": spec.security_sensitive,
            "source": "config" if isinstance(cfg_val, bool) else "default",
        }

    # dependency pass: a flag is only effective if all deps are effective
    changed = True
    while changed:
        changed = False
        for key, spec in _REGISTRY.items():
            if not out[key]["enabled"]:
                continue
            for dep in spec.depends_on:
                if dep in out and not out[dep]["enabled"]:
                    out[key]["enabled"] = False
                    out[key]["source"] = "dependency-off"
                    changed = True
                    break
    return out


def flag_enabled(settings: Any, key: str) -> bool:
    """Single-flag check with dependency resolution. Unknown key → False."""
    spec = _REGISTRY.get(key)
    if spec is None:
        return False
    return bool(effective_flags(settings)[key]["enabled"])


# Process-local kill switches — ops can force a flag off without config edit.
_KILLED: dict[str, bool] = {}


def kill(key: str, killed: bool = True) -> None:
    """Set/clear a runtime kill switch. Only flags with kill_switch=True
    honor this; it can only force OFF, never force ON."""
    spec = _REGISTRY.get(key)
    if spec is None:
        raise KeyError(f"unknown flag: {key}")
    if killed and not spec.kill_switch:
        raise ValueError(f"flag {key} does not support kill switch")
    _KILLED[key] = killed


def killed_flags() -> dict[str, bool]:
    return dict(_KILLED)


# ---------------------------------------------------------------------------
# V5 flag definitions — Phase 1 surface. All default OFF; enabling any of
# these does NOT bypass authz — flags gate availability only.
# ---------------------------------------------------------------------------

V5_FLAGS: tuple[FlagSpec, ...] = (
    FlagSpec("v5.universal_shell", "universal-interface", False, 1,
             "Adaptive left nav + right workspace shell (replaces page-grid)",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    FlagSpec("v5.resource_contracts", "platform-core", False, 1,
             "rama:// URN codec + resource registry + shared contracts",
             kill_switch=True),
    FlagSpec("v5.provider_gateway", "platform-core", False, 1,
             "Unified provider capability contract + policy envelope",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    FlagSpec("v5.task_runtime_v2", "jobs", False, 1,
             "Lease/reaper/idempotency/checkpoint hardening on jobs runtime",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    FlagSpec("v5.structured_renderer", "universal-interface", False, 1,
             "Block-schema renderer + citation resolution",
             depends_on=("v5.resource_contracts", "v5.universal_shell"),
             kill_switch=True),
    FlagSpec("v5.identity_links", "identity", False, 1,
             "External IdP account-linking table (federated login deferred)",
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.browser_session", "browser", False, 2,
             "Isolated browser-session service (Playwright/CDP spike first)",
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.shelf_notes", "knowledge", False, 4,
             "Personal Shelf Notes surface", kill_switch=True),
    FlagSpec("v5.studio_resources", "knowledge", False, 4,
             "Studio reusable-resource drafts (local drafts graduate to "
             "durable owner-scoped records)", kill_switch=True),
    FlagSpec("v5.research_missions", "research", False, 3,
             "Durable research missions (plan→retrieve→extract→synthesize→"
             "verify) over the V4 research engine + approval-gated actions",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    FlagSpec("v5.data_compute", "data", False, 6,
             "Tabular computation jobs: allowlisted ops + provenance "
             "manifests (foundations; no arbitrary code)",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    # ---- Phase 2: universal source intake (WP-13) -------------------------
    # Master gate for the whole /api/v5/intake surface. browse/inspect are
    # transient read-only ops gated by this alone; capture/import/index each
    # have their own flag so ops can enable intake stages independently.
    FlagSpec("v5.source_intake", "knowledge", False, 2,
             "Universal source intake: register/browse/inspect/capture/import/index",
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.intake_capture", "knowledge", False, 2,
             "Persist versioned source snapshots with provenance",
             depends_on=("v5.source_intake",), kill_switch=True),
    FlagSpec("v5.intake_import", "knowledge", False, 2,
             "Bring captured snapshots into the knowledge document pipeline",
             depends_on=("v5.source_intake",), kill_switch=True),
    FlagSpec("v5.intake_index", "knowledge", False, 2,
             "Trigger parse/chunk/embed indexing for imported source documents",
             depends_on=("v5.source_intake",), kill_switch=True),
    FlagSpec("v5.knowledge_index", "knowledge", False, 2,
             "V5 knowledge index service: source lifecycle + citation-ready "
             "retrieval adapter over KnowledgeIndex", kill_switch=True),
    FlagSpec("v5.evidence_verification", "knowledge", False, 3,
             "Claim-level citation verification, contradiction detection "
             "and uncertainty annotations (advisory only)",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    FlagSpec("v5.claim_evidence", "research-integrity", False, 3,
             "Phase-3 claim ledger + claim↔evidence relations "
             "(research domain; personal knowledge stays Phase-4)",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    FlagSpec("v5.citations", "knowledge", False, 2,
             "Repeatable authorized citation resolution: "
             "GET /api/v5/citations/{cite_id} → ResolvedCitation",
             depends_on=("v5.resource_contracts",), kill_switch=True),

    FlagSpec("v5.context_memory", "personalization", False, 8,
             "Scoped personal context: explicit-vs-inferred authority, "
             "confirmation gating, supersession (Phase 8 WP-20)",
             depends_on=("v5.resource_contracts",), kill_switch=True,
             security_sensitive=True),
    FlagSpec("v5.eng_workspace", "eng", False, 7,
             "Software-engineering workspace: repo intel + approval-gated "
             "patch proposals (Phase 7)",
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.capability_registry", "platform-core", False, 4,
             "Aggregated capability registry: GET /api/v5/capabilities "
             "(declares only implemented provider/compute/intake "
             "capabilities; locality from backend.is_local transport truth)",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    FlagSpec("v5.activity", "platform-core", False, 5,
             "Unified V5 activity/trace feed: v5 domain events + job "
             "states + token ledger (read-only, owner/workspace-scoped)",
             kill_switch=True),
    FlagSpec("v5.tool_gateway", "platform-core", False, 6,
             "V5 tool gateway: real read-only tools (knowledge.search / "
             "source.get / context.retrieve) dispatchable by agent workers "
             "through BoundToolGateway; approval-gated specs re-validate "
             "via V4 ApprovalService",
             depends_on=("v5.resource_contracts",),
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.eng_isolated_exec", "eng", False, 7,
             "WP-22: execute approved eng patches inside detached git "
             "worktrees (scrubbed env); promotion to the real repo is a "
             "separate eng.patch.promote approval bound to the verified "
             "tree hash",
             depends_on=("v5.eng_workspace",),
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.agent_registry", "platform-core", False, 5,
             "V5 agent registry: unified catalog+supervisor discovery view "
             "(GET /api/v5/agents and /api/v5/agents/{id}) over versioned "
             "profile pins",
             depends_on=("v5.resource_contracts",), kill_switch=True),
    FlagSpec("v5.trust", "trust-governance", False, 7,
             "Part-7 governance snapshot: GET /api/v5/trust/summary — "
             "read-only aggregation over claims/context/approvals/agents/"
             "audit-denials/flags, admin-or-owner scoped",
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.agent_runtime", "platform-core", False, 5,
             "MT-4 WP-02/03: production composition root for the V5 agent "
             "runtime — catalog + supervisor (SQLite) + worker adapter + "
             "real tool gateway + handoff ref/approval adapters",
             depends_on=("v5.resource_contracts",),
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.agent_observability", "agents", False, 5,
             "WP-14 (MT4): read-only agent observability — GET "
             "/api/v5/agents/health, /api/v5/agents/{id}/tasks and "
             "/api/v5/missions/{id}/graph over the AgentSupervisor store, "
             "task runtime and domain events; owner-or-admin scoped",
             security_sensitive=True, kill_switch=True),
    FlagSpec("v5.content_documents", "content", False, 1,
             "Plan 11 RG-00: canonical ContentBlock documents — "
             "create/save/revisions/list/export (markdown/html/text) "
             "under /api/v5/documents, owner-or-project authorized",
             depends_on=("v5.resource_contracts",), kill_switch=True),
)

for _spec in V5_FLAGS:
    register(_spec)

# Registry self-validation at import: broken deps/cycles fail loudly here.
validate_registry()


def v5_flags(settings: Any) -> dict[str, dict[str, Any]]:
    """Effective V5 flag map — drop-in for routers (mirrors v4_flags shape)."""
    return effective_flags(settings)


def v5_flag_enabled(settings: Any, key: str) -> bool:
    return flag_enabled(settings, key)
