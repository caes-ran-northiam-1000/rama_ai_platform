"""V5 acceptance framework — one runnable proof per integrated capability.

Each :class:`Capability` maps a shipped V5 surface to:

* ``modules``   — importable ``rama_server`` modules that must import cleanly;
* ``flags``     — keys in the V5 FlagRegistry (``v5/flags.py``) that must be
                  registered with ``default=False`` (flags gate availability
                  only — never authorization);
* ``router``    — optional FastAPI router module; its source must declare the
                  ``endpoint_markers`` *and* the flag literal(s), and the
                  router must be mounted in ``app.py``;
* ``wiring``    — ``(repo-relative file, substrings)`` static checks for
                  library-level capabilities that have no router of their own;
* ``proofs``    — the real pytest path(s) (relative to ``rama-platform/``)
                  executed in a subprocess so failures surface the genuine
                  suite output.

The suite is intentionally cheap: import checks + source assertions + one
subprocess pytest call per capability — never the full platform suite.
Run from ``rama-platform/``: ``pytest tests/acceptance -x -q``.
"""
from __future__ import annotations

import importlib
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
PLATFORM_ROOT = HERE.parents[2]          # rama-platform/
REPO_ROOT = PLATFORM_ROOT.parent        # repo root
MATRIX_DOC = REPO_ROOT / "docs" / "v5" / "ACCEPTANCE_MATRIX.md"
APP_PY = PLATFORM_ROOT / "backend" / "rama_server" / "app.py"

# Generous per-capability ceiling; the slowest proof dir (tests/execution +
# tests/agents + wp22) finishes in ~35 s including interpreter startup.
PROOF_TIMEOUT_S = 600


@dataclass(frozen=True)
class Capability:
    id: str
    title: str
    wp: str
    modules: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    router: str | None = None            # e.g. "rama_server.routers.v5_intake"
    router_alias: str | None = None      # name used in app.py include_router
    endpoint_markers: tuple[str, ...] = ()
    wiring: tuple[tuple[str, tuple[str, ...]], ...] = ()
    proofs: tuple[str, ...] = ()
    status: str = "integrated"
    notes: str = ""


# ---------------------------------------------------------------------------
# Capability → proof mapping (see docs/v5/ACCEPTANCE_MATRIX.md)
# ---------------------------------------------------------------------------

CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        id="wp04-provider-gateway",
        title="ProviderGateway — policy envelope, capability routing, adapters",
        wp="WP-04",
        modules=("rama_server.v5.gateway", "rama_server.v5.gateway.gateway",
                 "rama_server.v5.gateway.errors"),
        flags=("v5.provider_gateway",),
        # No dedicated router: app.py wires ProviderGateway onto app.state
        # only while the flag is on (fail-safe try/except at boot).
        wiring=(("backend/rama_server/app.py",
                 ("v5.provider_gateway", "ProviderGateway",
                  "ModelManagerGatewayAdapter")),),
        proofs=("tests/test_v5_wp04.py",),
    ),
    Capability(
        id="wp06-identity-session",
        title="V5 session/identity view over the existing Principal",
        wp="WP-06",
        modules=("rama_server.routers.v5_flags",),
        flags=("v5.identity_links",),
        router="rama_server.routers.v5_flags",
        router_alias="v5_flags",
        endpoint_markers=("/api/v5/session", '"v5.identity_links"'),
        proofs=("tests/test_v5_wp06.py",),
        notes="Read-only view of the canonical Principal; no second identity "
              "system. Flag off → authenticated 404.",
    ),
    Capability(
        id="wp13-source-intake",
        title="Universal source intake — register/browse/inspect/capture/"
              "import/index",
        wp="WP-13",
        modules=("rama_server.v5.intake", "rama_server.v5.intake.service",
                 "rama_server.v5.intake.store", "rama_server.v5.intake.jobs"),
        flags=("v5.source_intake", "v5.intake_capture", "v5.intake_import",
               "v5.intake_index"),
        router="rama_server.routers.v5_intake",
        router_alias="v5_intake",
        endpoint_markers=("/api/v5/intake", '"/sources"',
                          '"v5.source_intake"', '"v5.intake_capture"',
                          '"v5.intake_import"', '"v5.intake_index"'),
        proofs=("tests/test_v5_wp13.py",),
        notes="Master flag gates the surface; each action flag gates its own "
              "stage independently (browse/inspect need only the master).",
    ),
    Capability(
        id="wp14-source-parse",
        title="V5 parse pipeline — normalize/structure + provenance sidecar",
        wp="WP-14",
        modules=("rama_server.v5.parse", "rama_server.v5.parse.models",
                 "rama_server.v5.parse.normalize", "rama_server.v5.parse.store",
                 "rama_server.v5.parse.structure"),
        # Parse runs inside the intake ``index`` action → gated by
        # v5.intake_index (and the v5.knowledge_index service flag family).
        flags=("v5.intake_index", "v5.knowledge_index"),
        wiring=(("backend/rama_server/v5/intake/service.py",
                 ("from ..parse import", "v5_parse.sqlite3")),),
        proofs=("tests/test_v5_wp14_parse.py",),
        status="integrated",
        notes="Library pipeline wired into POST /api/v5/intake/sources/{id}/"
              "index; provenance persisted to v5_parse.sqlite3.",
    ),
    Capability(
        id="wp15-knowledge-index",
        title="V5 knowledge index service — source lifecycle + citation-ready "
              "retrieval adapter",
        wp="WP-15",
        modules=("rama_server.v5.index_service",),
        flags=("v5.knowledge_index", "v5.citations"),
        wiring=(("backend/rama_server/routers/v5_citations.py",
                 ("V5IndexService", "resolve_citation_detail")),),
        proofs=("tests/test_v5_wp15.py",),
        notes="Service layer consumed by the citations resolver and the intake "
              "index path; v5.knowledge_index is the declared surface flag.",
    ),
    Capability(
        id="wp16-claim-evidence",
        title="Claim ledger + claim↔evidence links (research domain)",
        wp="WP-16",
        modules=("rama_server.v5.evidence", "rama_server.v5.evidence.claims"),
        flags=("v5.claim_evidence",),
        router="rama_server.routers.v5_evidence",
        router_alias="v5_evidence",
        endpoint_markers=("/api/v5/claims", '"v5.claim_evidence"',
                          "/api/v5/evidence-links"),
        proofs=("tests/test_v5_wp16.py",),
    ),
    Capability(
        id="wp17-evidence-verification",
        title="Claim-level citation verification, contradiction detection, "
              "uncertainty (advisory)",
        wp="WP-17",
        modules=("rama_server.v5.verification",),
        flags=("v5.evidence_verification",),
        wiring=(("backend/rama_server/routers/v4_research.py",
                 ("def _answer_verifier", "v5.evidence_verification",
                  "answer_verifier=_answer_verifier(request)")),),
        proofs=("tests/test_v5_wp17.py",
                "tests/test_v5_verification_wiring.py"),
        notes="Integrated into V5 research mission results behind the "
              "v5.evidence_verification flag. Output remains explicitly "
              "advisory; the rule-based lexical method is not semantic "
              "entailment or a truth guarantee. No standalone endpoint.",
    ),
    Capability(
        id="wp18-research-missions",
        title="Durable research missions — plan→retrieve→extract→synthesize→"
              "verify over V4 engine + approval-gated actions",
        wp="WP-18",
        modules=("rama_server.v5.research", "rama_server.v5.research.service",
                 "rama_server.v5.research.runner", "rama_server.v5.research.store",
                 "rama_server.v5.research.ledger", "rama_server.v5.research.jobs",
                 "rama_server.v5.research.synthesis"),
        flags=("v5.research_missions",),
        router="rama_server.routers.v5_research",
        router_alias="v5_research",
        endpoint_markers=("/api/v5/research", '"/missions"',
                          '"v5.research_missions"'),
        proofs=("tests/test_v5_wp18.py", "tests/test_v5_p2_research_ledger.py",
                "tests/test_v5_p2_research_wire.py",
                "tests/test_v5_p3_mission_bridge.py"),
        notes="Mission runs dispatch through the Sydney job runtime "
              "(v5.research_run) when sydney_jobs_v1 is on.",
    ),
    Capability(
        id="wp19-shelf-notes",
        title="Personal Shelf Notes — versioned notes, tags, promotion",
        wp="WP-19",
        modules=("rama_server.v5.shelf_notes",),
        flags=("v5.shelf_notes",),
        router="rama_server.routers.v5_shelf_notes",
        router_alias="v5_shelf_notes",
        endpoint_markers=("/api/v5/shelf/notes", '"v5.shelf_notes"'),
        proofs=("tests/test_v5_wp19.py",),
    ),
    Capability(
        id="wp20-context-memory",
        title="Scoped personal context — explicit-vs-inferred authority, "
              "confirmation gating, supersession",
        wp="WP-20",
        modules=("rama_server.v5.context", "rama_server.v5.context.service",
                 "rama_server.v5.context.model",
                 "rama_server.v5.context.orchestration"),
        flags=("v5.context_memory",),
        router="rama_server.routers.v5_context",
        router_alias="v5_context",
        endpoint_markers=("/api/v5/context/items", '"v5.context_memory"',
                          "/api/v5/context/retrieve"),
        proofs=("tests/test_v5_wp20.py",),
        notes="security_sensitive flag — inferred items require confirmation "
              "before retrieval influence.",
    ),
    Capability(
        id="wp21-data-compute",
        title="Tabular computation jobs — allowlisted ops + provenance "
              "manifests (no arbitrary code)",
        wp="WP-21",
        modules=("rama_server.v5.compute", "rama_server.v5.compute.contracts",
                 "rama_server.v5.compute.executor", "rama_server.v5.compute.io",
                 "rama_server.v5.compute.jobs", "rama_server.v5.compute.ops"),
        flags=("v5.data_compute",),
        router="rama_server.routers.v5_compute",
        router_alias="v5_compute",
        endpoint_markers=("/api/v5/compute", '"/run"', '"v5.data_compute"'),
        proofs=("tests/test_v5_wp21_compute.py", "tests/test_v5_compute_api.py"),
        notes="Sync executor persists result+manifest artifacts; durable "
              "v5.compute_run jobs adopted when sydney_jobs_v1 is on.",
    ),
    Capability(
        id="wp22-eng-workspace",
        title="Software-engineering workspace — repo intel + approval-gated "
              "patch proposals",
        wp="WP-22",
        modules=("rama_server.v5.eng", "rama_server.v5.eng.repo_intel",
                 "rama_server.v5.eng.patches", "rama_server.v5.eng.worktrees"),
        flags=("v5.eng_workspace", "v5.eng_isolated_exec"),
        router="rama_server.routers.v5_eng",
        router_alias="v5_eng",
        endpoint_markers=("/api/v5/eng/repos", '"v5.eng_workspace"',
                          '"v5.eng_isolated_exec"', "/api/v5/eng/approvals/"),
        proofs=("tests/test_v5_wp22_eng.py", "tests/test_v5_wp22_isolation.py"),
        notes="eng_isolated_exec adds detached-worktree execution; promotion "
              "to the real repo is a separate approval bound to the verified "
              "tree hash.",
    ),
    Capability(
        id="execution-spine",
        title="Execution spine — task graph dispatch, checkpoints, "
              "idempotency, job adapter over Sydney JobStore",
        wp="spine",
        modules=("rama_server.v5.execution", "rama_server.v5.execution.coordinator",
                 "rama_server.v5.execution.dispatch", "rama_server.v5.execution.graph",
                 "rama_server.v5.execution.checkpoints",
                 "rama_server.v5.execution.idempotency",
                 "rama_server.v5.execution.job_adapter",
                 "rama_server.v5.execution.policy",
                 "rama_server.v5.task_runtime"),
        flags=("v5.task_runtime_v2",),
        router="rama_server.routers.v5_tasks",
        router_alias="v5_tasks",
        endpoint_markers=("/api/v5/tasks", '"v5.task_runtime_v2"'),
        proofs=("tests/execution", "tests/test_v5_wp05.py",
                "tests/test_v5_p5_job_adopt.py"),
        notes="DispatchRun submits v5.task jobs to the shared Sydney JobStore; "
              "/api/v5/tasks is the flag-gated admin surface.",
    ),
    Capability(
        id="agents-runtime",
        title="Integrated agent runtime — catalog, profiles, real worker "
              "implementations, mission dispatch, member-safe discovery",
        wp="spine",
        modules=(
            "rama_server.v5.agents",
            "rama_server.v5.agents.catalog",
            "rama_server.v5.agents.composition",
            "rama_server.v5.agents.context",
            "rama_server.v5.agents.default_profiles",
            "rama_server.v5.agents.delegation",
            "rama_server.v5.agents.events",
            "rama_server.v5.agents.handoff",
            "rama_server.v5.agents.handoff_validation",
            "rama_server.v5.agents.implementations",
            "rama_server.v5.agents.profiles",
            "rama_server.v5.agents.registry",
            "rama_server.v5.agents.routing",
            "rama_server.v5.agents.supervisor",
            "rama_server.v5.agents.worker",
            "rama_server.v5.execution.task_handler",
            "rama_server.v5.tools.gateway",
            "rama_server.routers.v5_agents",
            "rama_server.routers.v5_agent_catalog",
            "rama_server.routers.v5_missions",
        ),
        flags=(
            "v5.resource_contracts",
            "v5.agent_runtime",
            "v5.agent_registry",
            "v5.task_runtime_v2",
        ),
        wiring=(
            ("backend/rama_server/app.py",
             ("pipeline_implementations", "v5_agent_implementations")),
            ("backend/rama_server/v5/agents/composition.py",
             ("AgentWorkerAdapter", "worker_for_principal")),
            ("backend/rama_server/v5/execution/task_handler.py",
             ('bound_factory = _get(runtime, "worker_for_principal")',
              "AgentWorkerAdapter")),
            ("backend/rama_server/routers/v5_missions.py",
             ("def v5_mission_capabilities", "_resolve_capability",
              "v5.task_runtime_v2")),
            ("backend/rama_server/routers/v5_agents.py",
             ("def v5_agents_discovery", "require_agent_admin",
              "AGENT_FLAG")),
            ("backend/rama_server/routers/v5_agent_catalog.py",
             ("require_registry_admin", "agent_registry")),
        ),
        proofs=(
            "tests/agents",
            "tests/test_v5_agent_registry.py",
            "tests/test_v5_missions_p10_http.py",
            "tests/test_v5_e2e_mission_agent.py",
        ),
        status="integrated",
        notes="Production researcher/orchestrator implementations are bound "
              "through the canonical task handler and principal-scoped worker. "
              "Mission capability discovery rejects registered profiles with "
              "no runnable implementation. Full inventory is admin-only; "
              "member discovery returns a sanitized projection. Engineering "
              "and validator profiles remain visible but unavailable until "
              "their production execution adapters are implemented.",
    ),
    Capability(
        id="boundary-contracts",
        title="Boundary contract layer — URN/resource validation helpers over "
              "v5.contracts + v5.resources",
        wp="foundation",
        modules=("rama_server.v5.boundary", "rama_server.v5.contracts",
                 "rama_server.v5.resources"),
        flags=("v5.resource_contracts",),
        proofs=("tests/test_v5_boundary.py", "tests/test_v5_wp01.py",
                "tests/test_v5_wp01r.py", "tests/test_v5_wp02.py",
                "tests/test_v5_wp03.py"),
        status="library",
        notes="Additive validation layer; resource_contracts is the Phase-1 "
              "foundation flag most other V5 flags depend on.",
    ),
    Capability(
        id="citations-resolution",
        title="Repeatable authorized citation resolution — "
              "GET /api/v5/citations/{cite_id} → ResolvedCitation",
        wp="WP-15",
        modules=("rama_server.v5.index_service",),
        flags=("v5.citations", "v5.claim_evidence"),
        router="rama_server.routers.v5_citations",
        router_alias="v5_citations",
        endpoint_markers=("/api/v5/citations/", '"v5.citations"',
                          '"v5.claim_evidence"'),
        proofs=("tests/test_v5_citations.py",),
        notes="Resolution is owner/workspace-scoped and 404-safe; Phase-3/4 "
              "boundary enforced in the service.",
    ),
    Capability(
        id="evidence-lineage",
        title="Evidence lineage — resolve evidence refs across intake "
              "snapshots, imported chunks and URNs; consistency auditor",
        wp="WP-16",
        modules=("rama_server.v5.evidence.lineage", "rama_server.v5.evidence.audit"),
        flags=("v5.claim_evidence",),
        wiring=(("backend/rama_server/v5/evidence/audit.py",
                 ("from .lineage import", "LineageService")),),
        proofs=("tests/test_v5_evidence_lineage.py", "tests/test_v5_p2_provenance.py",
                "tests/test_v5_p2_authz.py"),
        notes="LineageService resolves per-domain (research/personal); the "
              "auditor flags cross-domain boundary violations.",
    ),
    Capability(
        id="activity-feed",
        title="Unified V5 activity/trace feed — domain events + job states + "
              "token ledger, read-only owner/workspace-scoped",
        wp="WP-P7",
        modules=("rama_server.v5.activity",),
        flags=("v5.activity",),
        router="rama_server.routers.v5_activity",
        router_alias="v5_activity",
        endpoint_markers=("/api/v5/activity", '"v5.activity"'),
        proofs=("tests/test_v5_p7_activity.py",),
    ),
    Capability(
        id="agent-observability",
        title="Agent observability — supervisor health rollup, per-agent "
              "assignment history, mission delegation graph",
        wp="MT4-WP14",
        modules=("rama_server.v5.agents.observability",),
        flags=("v5.agent_observability",),
        router="rama_server.routers.v5_observability",
        router_alias="v5_observability",
        endpoint_markers=("/api/v5/agents/health", "/api/v5/missions/",
                          "/api/v5/agents/", '"v5.agent_observability"'),
        proofs=("tests/test_v5_mt4_observability.py",),
        notes="Read-only projections over the AgentSupervisor store, "
              "v4_domain_events and v4_agent_runs; mission graph is "
              "owner-or-admin scoped.",
    ),
)

CAPABILITY_IDS = [c.id for c in CAPABILITIES]


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def _import(module: str):
    return importlib.import_module(module)


@pytest.mark.parametrize("cap", CAPABILITIES, ids=CAPABILITY_IDS)
def test_modules_importable(cap: Capability) -> None:
    """Every module backing the capability imports cleanly."""
    for mod in cap.modules:
        _import(mod)  # raises → capability absent/broken


@pytest.mark.parametrize("cap", CAPABILITIES, ids=CAPABILITY_IDS)
def test_flags_registered_default_off(cap: Capability) -> None:
    """Declared flags exist in the V5 FlagRegistry and default OFF."""
    from rama_server.v5 import flags as v5flags

    for key in cap.flags:
        spec = v5flags.get(key)
        assert spec is not None, f"{cap.id}: flag {key} not registered"
        assert spec.default is False, (
            f"{cap.id}: flag {key} defaults ON — V5 flags must ship dark")
        assert spec.kill_switch, f"{cap.id}: flag {key} lacks a kill switch"


@pytest.mark.parametrize("cap", CAPABILITIES, ids=CAPABILITY_IDS)
def test_surface_declared_and_flag_gated(cap: Capability) -> None:
    """Router endpoints + wiring sites exist and reference their flag(s)."""
    if cap.router is not None:
        router_mod = _import(cap.router)
        src = Path(router_mod.__file__).read_text(encoding="utf-8")
        for marker in cap.endpoint_markers:
            assert marker in src, (
                f"{cap.id}: endpoint/flag marker {marker!r} missing from "
                f"{cap.router}")
        app_src = APP_PY.read_text(encoding="utf-8")
        assert f"{cap.router_alias}.router" in app_src, (
            f"{cap.id}: {cap.router_alias}.router not mounted in app.py")
    for rel, needles in cap.wiring:
        path = PLATFORM_ROOT / rel
        assert path.is_file(), f"{cap.id}: wiring file missing: {rel}"
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            assert needle in text, (
                f"{cap.id}: {needle!r} not found in {rel}")


@pytest.mark.parametrize("cap", CAPABILITIES, ids=CAPABILITY_IDS)
def test_proof_suite_passes(cap: Capability) -> None:
    """Run the capability's real proof test file(s) in a subprocess."""
    assert cap.proofs, f"{cap.id}: no proof tests mapped"
    for rel in cap.proofs:
        target = PLATFORM_ROOT / rel
        assert target.exists(), f"{cap.id}: proof path missing: {rel}"
    cmd = [sys.executable, "-m", "pytest", *cap.proofs, "-x", "-q",
           "--no-header", "-p", "no:cacheprovider"]
    proc = subprocess.run(cmd, cwd=PLATFORM_ROOT, capture_output=True,
                          text=True, timeout=PROOF_TIMEOUT_S)
    tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-25:])
    assert proc.returncode == 0, (
        f"{cap.id}: proof suite failed ({' '.join(cap.proofs)})\n{tail}")


def test_acceptance_matrix_doc_covers_all() -> None:
    """docs/v5/ACCEPTANCE_MATRIX.md exists and names every capability."""
    assert MATRIX_DOC.is_file(), f"missing {MATRIX_DOC}"
    text = MATRIX_DOC.read_text(encoding="utf-8")
    for cid in CAPABILITY_IDS:
        assert cid in text, f"capability {cid} absent from ACCEPTANCE_MATRIX.md"
    # sanity: the doc must carry the required columns
    for col in ("Capability", "Proof test", "Flag", "Status"):
        assert col in text, f"ACCEPTANCE_MATRIX.md missing column {col!r}"



def test_acceptance_matrix_status_and_proofs_match_catalog() -> None:
    """Prevent the executable catalog and published matrix from drifting."""
    text = MATRIX_DOC.read_text(encoding="utf-8")
    rows: dict[str, list[str]] = {}
    for line in text.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        if len(cells) != 8:
            continue
        capability_id = cells[0].strip("`")
        rows[capability_id] = cells

    assert set(rows) == set(CAPABILITY_IDS), (
        "acceptance matrix rows must match the executable capability catalog")

    for cap in CAPABILITIES:
        row = rows[cap.id]
        assert row[7] == cap.status, (
            f"{cap.id}: matrix status {row[7]!r} != executable status {cap.status!r}")
        proof_cell = row[6]
        for proof in cap.proofs:
            proof_name = Path(proof).name
            assert proof_name in proof_cell, (
                f"{cap.id}: proof {proof!r} is missing from the matrix")
