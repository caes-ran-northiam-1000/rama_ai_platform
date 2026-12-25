# Rama V5 — Acceptance Matrix

Runnable acceptance checks for every integrated V5 capability. Each row maps a
capability (check id) to its module surface, V5 flag(s), HTTP endpoint (where
one exists), proof test file(s), and current status.

The executable form of this matrix is
`rama-platform/tests/acceptance/test_v5_acceptance.py` — run:

```bash
cd rama-platform && /opt/anaconda3/bin/python3 -m pytest tests/acceptance -x -q
```

Each parametrized check verifies (a) the backing modules import cleanly,
(b) every declared flag is registered in `v5/flags.py` with `default=False`
(flags gate availability only — never authorization), (c) router endpoints
declare their flag literal and are mounted in `app.py`, and (d) the mapped
proof test file(s) pass in a subprocess.

Status vocabulary follows `RAMA_V5_INTEGRATION_ACCEPTANCE_FRAMEWORK.md`:
**integrated** = flag-gated surface live and proof suite green;
**library** = proven module layer with no dedicated HTTP surface yet. A capability may still be integrated through another flag-gated product flow when its wiring and end-to-end result are covered by proof tests.

| Check ID | Capability | WP | Module(s) | Flag(s) — all default OFF | Endpoint / wiring | Proof test(s) | Status |
|---|---|---|---|---|---|---|---|
| `wp04-provider-gateway` | ProviderGateway — policy envelope, capability routing, adapters | WP-04 | `v5.gateway` | `v5.provider_gateway` | wired onto `app.state` in `app.py` (fail-safe) | `tests/test_v5_wp04.py` | integrated |
| `wp06-identity-session` | V5 session/identity view over the existing Principal | WP-06 | `routers.v5_flags` | `v5.identity_links` | `GET /api/v5/session` | `tests/test_v5_wp06.py` | integrated |
| `wp13-source-intake` | Universal source intake — register/browse/inspect/capture/import/index | WP-13 | `v5.intake.*` | `v5.source_intake`, `v5.intake_capture`, `v5.intake_import`, `v5.intake_index` | `/api/v5/intake/sources*` | `tests/test_v5_wp13.py` | integrated |
| `wp14-source-parse` | V5 parse pipeline — normalize/structure + provenance sidecar | WP-14 | `v5.parse.*` | `v5.intake_index`, `v5.knowledge_index` | runs inside intake `index` action; provenance → `v5_parse.sqlite3` | `tests/test_v5_wp14_parse.py` | integrated |
| `wp15-knowledge-index` | V5 knowledge index service — source lifecycle + citation-ready retrieval adapter | WP-15 | `v5.index_service` | `v5.knowledge_index`, `v5.citations` | consumed by citations resolver + intake index | `tests/test_v5_wp15.py` | integrated |
| `wp16-claim-evidence` | Claim ledger + claim↔evidence links (research domain) | WP-16 | `v5.evidence.claims` | `v5.claim_evidence` | `/api/v5/claims*`, `/api/v5/evidence-links*` | `tests/test_v5_wp16.py` | integrated |
| `wp17-evidence-verification` | Claim-level citation verification, contradiction detection, uncertainty (advisory) | WP-17 | `v5.verification` | `v5.evidence_verification` | advisory report attached to V5 research mission results when enabled; no standalone verification endpoint | `tests/test_v5_wp17.py`, `tests/test_v5_verification_wiring.py` | integrated |
| `wp18-research-missions` | Durable research missions — plan→retrieve→extract→synthesize→verify over V4 engine + approval-gated actions | WP-18 | `v5.research.*` | `v5.research_missions` | `/api/v5/research/missions*` (runs via `v5.research_run` job when `sydney_jobs_v1` on) | `tests/test_v5_wp18.py`, `test_v5_p2_research_ledger.py`, `test_v5_p2_research_wire.py`, `test_v5_p3_mission_bridge.py` | integrated |
| `wp19-shelf-notes` | Personal Shelf Notes — versioned notes, tags, promotion | WP-19 | `v5.shelf_notes` | `v5.shelf_notes` | `/api/v5/shelf/notes*` | `tests/test_v5_wp19.py` | integrated |
| `wp20-context-memory` | Scoped personal context — explicit-vs-inferred authority, confirmation gating, supersession | WP-20 | `v5.context.*` | `v5.context_memory` (security-sensitive) | `/api/v5/context/items*`, `/api/v5/context/retrieve` | `tests/test_v5_wp20.py` | integrated |
| `wp21-data-compute` | Tabular computation jobs — allowlisted ops + provenance manifests (no arbitrary code) | WP-21 | `v5.compute.*` | `v5.data_compute` | `/api/v5/compute/ops|run|runs/{id}` (durable `v5.compute_run` job when `sydney_jobs_v1` on) | `tests/test_v5_wp21_compute.py`, `tests/test_v5_compute_api.py` | integrated |
| `wp22-eng-workspace` | Software-engineering workspace — repo intel + approval-gated patch proposals | WP-22 | `v5.eng.*` | `v5.eng_workspace`, `v5.eng_isolated_exec` | `/api/v5/eng/repos*`, `/api/v5/eng/patches*`, `/api/v5/eng/approvals*` | `tests/test_v5_wp22_eng.py`, `tests/test_v5_wp22_isolation.py` | integrated |
| `execution-spine` | Execution spine — task graph dispatch, checkpoints, idempotency, job adapter over Sydney JobStore | spine | `v5.execution.*`, `v5.task_runtime` | `v5.task_runtime_v2` | `/api/v5/tasks*`; `DispatchRun` → Sydney `JobStore` (`v5.task` jobs) | `tests/execution/`, `tests/test_v5_wp05.py`, `tests/test_v5_p5_job_adopt.py` | integrated |
| `agents-runtime` | Integrated agents — catalog, production implementations, principal-bound mission dispatch, member-safe discovery | spine | `v5.agents.*`, `v5.execution.task_handler`, agent/mission routers | `v5.resource_contracts`, `v5.agent_runtime`, `v5.agent_registry`, `v5.task_runtime_v2` | `/api/v5/missions/capabilities`, `/api/v5/agents/discovery`, admin-only `/api/v5/agents*` and `/api/v5/agent-catalog*`; production provider → worker → Sydney job handler | `tests/agents/`, `tests/test_v5_agent_registry.py`, `tests/test_v5_missions_p10_http.py`, `tests/test_v5_e2e_mission_agent.py` | integrated |
| `boundary-contracts` | Boundary contract layer — URN/resource validation helpers over `v5.contracts` + `v5.resources` | foundation | `v5.boundary`, `v5.contracts`, `v5.resources` | `v5.resource_contracts` | validation layer over contracts/resources | `tests/test_v5_boundary.py`, `test_v5_wp01.py`, `test_v5_wp01r.py`, `test_v5_wp02.py`, `test_v5_wp03.py` | library |
| `citations-resolution` | Repeatable authorized citation resolution — `GET /api/v5/citations/{cite_id}` → ResolvedCitation | WP-15 | `v5.index_service` | `v5.citations`, `v5.claim_evidence` | `GET /api/v5/citations/{cite_id}` | `tests/test_v5_citations.py` | integrated |
| `evidence-lineage` | Evidence lineage — resolve evidence refs across intake snapshots, imported chunks and URNs; consistency auditor | WP-16 | `v5.evidence.lineage`, `v5.evidence.audit` | `v5.claim_evidence` | service layer; auditor flags cross-domain violations | `tests/test_v5_evidence_lineage.py`, `test_v5_p2_provenance.py`, `test_v5_p2_authz.py` | integrated |
| `activity-feed` | Unified V5 activity/trace feed — domain events + job states + token ledger, read-only owner/workspace-scoped | WP-P7 | `v5.activity` | `v5.activity` | `GET /api/v5/activity` | `tests/test_v5_p7_activity.py` | integrated |
| `agent-observability` | Agent observability — supervisor health rollup, per-agent assignment history, mission delegation graph (missions→tasks→runs→agents→handoffs) | MT4-WP14 | `v5.agents.observability` | `v5.agent_observability` (security-sensitive) | `GET /api/v5/agents/health`, `GET /api/v5/agents/{id}/tasks`, `GET /api/v5/missions/{id}/graph` | `tests/test_v5_mt4_observability.py` | integrated |

## Notes

- **Flag defaults**: every flag above registers `default=False` in
  `rama_server/v5/flags.py`; repo `config.json → "v5"` currently enables only
  `resource_contracts_v1`, `universal_shell_v1`, `structured_renderer_v1`,
  `shelf_notes_v1`, `claim_evidence_v1`. The acceptance checks assert the
  registry contract (registered + default OFF + kill switch), not the repo's
  current enablement — enabling is an ops decision per environment.
- **Dependency chain**: `v5.resource_contracts` is the Phase-1 foundation;
  `provider_gateway`, `task_runtime_v2`, `agent_runtime`,
  `agent_registry`, `research_missions`, `data_compute`, `context_memory`,
  `citations` and `evidence_verification` declare it in their dependency
  chain, so they cannot be effective while it is off.
- **Agent capability truth**: mission capability discovery checks the actual
  production worker implementation provider as well as catalog registration
  and supervisor availability. Profiles without runnable implementations
  remain visible but unavailable; they cannot be launched by bypassing the UI.
  The operational inventory is admin-only; ordinary members receive the
  sanitized discovery projection.
- **Cross-cutting gates**: research/compute/intake durable runs additionally
  ride `sydney_jobs_v1` (Sydney job runtime) and `sydney_connector_sync_v1`
  for connector sync — outside the V5 flag registry.
- **Evidence class**: the proof suites are E2/E3 (focused + integration tests
  with real `create_app`, sqlite stores and auth). Operational E5 evidence
  (backup/restore of `v5_*.sqlite3` stores) is covered by
  `scripts/backup_restore.py` runbooks, not this matrix.
