# Grace Resource Catalog

## Choose resources by task

| Need | Start with | Then use |
|---|---|---|
| Study reusable AI capability code from builder_codes2.md | [AI Capability Library](ai_capability_library/README.md) | Relevant existing codebook, module blueprint and active prompt |
| Understand whole Rama | [Grace Master Engineering Atlas](grace_plan/GRACE_MASTER_ENGINEERING_ATLAS.md) | [Grace Plan](../v5.md) (docs/v5 deleted 2026-11-29), [Roadmap Field Manual](grace_plan/ROADMAP_ENGINEERING_FIELD_MANUAL.md) |
| Current status | [CURRENT_STATE](CURRENT_STATE.md), [progress.md](../progress.md) | Active Master Build Prompt |
| API/backend contract | [Codebook 01](code_library/01_SHARED_CONTRACTS_AND_BOUNDARIES.md), [Backend Contract Frame](frames/BACKEND_CONTRACT_FRAME.md) | [Contract discovery playbook](engineering_playbook/CONTRACT_DISCOVERY_AND_API_INTEGRATION.md) |
| Frontend boundary/state | [Codebook 02](code_library/02_FRONTEND_REACT_AND_STATE.md) | [RG-I domain recipes](RG-I/DOMAIN_BOUNDARIES_API_STATE_RECIPES.md) |
| Backend service/persistence | [Codebook 03](code_library/03_BACKEND_FASTAPI_DOMAIN_SERVICES.md) | [Domain modules](modules/README.md), backend tests |
| Streaming/mission lifecycle | [Codebook 04](code_library/04_STREAMING_RUNS_AND_ORCHESTRATION.md) | [RG-R streaming cookbook](RG-R/STREAMING_RESILIENCE_COOKBOOK.md) |
| Rich renderer/block | [Codebook 05](code_library/05_RENDERING_AND_MULTIMODAL.md), [Renderer Frame](frames/RENDERER_BLOCK_FRAME.md) | [RG-R block cookbook](RG-R/BLOCK_CONTRACT_AND_RENDERER_COOKBOOK.md) |
| Research/RAG/citations | [Codebook 06](code_library/06_RESEARCH_RAG_EVIDENCE.md) | [RG-Q claim/citation recipes](RG-Q/CLAIM_CITATION_ACTION_PRIVACY_RECIPES.md) |
| Agents/tools/security | [Codebook 07](code_library/07_AGENTS_TOOLS_AND_SAFETY.md) | [Security threat model](engineering_playbook/SECURITY_RENDERING_THREAT_MODEL.md) |
| Workspaces/actions/artifacts | [Codebook 08](code_library/08_ARTIFACTS_WORKSPACES_AND_ACTIONS.md) | [FE recipes](FE/WORKSPACE_MODULE_RECIPES_FE00_FE09.md) |
| Testing/evaluation/release | [Codebook 09](code_library/09_TESTING_EVALUATION_OBSERVABILITY.md), [Deep recipe 14](code_library/14_DEEP_END_TO_END_AND_EVALUATION_RECIPE.md) | [Testing/evidence](engineering_playbook/TESTING_GOLDEN_CORPUS_AND_EVIDENCE.md), release playbook |
| Deep frontend/backend integration | [Recipe 10](code_library/10_DEEP_FRONTEND_DOMAIN_RECIPE.md), [Recipe 11](code_library/11_DEEP_BACKEND_SERVICE_RECIPE.md) | relevant module and contract frame |
| Deep rendering/research | [Recipe 12](code_library/12_DEEP_CONTENT_BLOCK_AND_RENDERER_RECIPE.md), [Recipe 13](code_library/13_DEEP_RESEARCH_AND_AGENT_RECIPE.md) | RG-R/RG-Q specialist guides |
| Plan a complete full-stack slice | [Full-stack vertical slice playbook](engineering_playbook/FULL_STACK_VERTICAL_SLICE_PLAYBOOK.md), [Full-stack prompt template](templates/FULL_STACK_MASTER_BUILD_PROMPT.md) | [Delivery/review standard](engineering_playbook/FULL_STACK_DELIVERY_AND_REVIEW_STANDARD.md), relevant domain map |
| Understand current webapp ↔ backend alignment | [Live surface/backend map](architecture/WEBAPP_V5_LIVE_SURFACE_BACKEND_MAP.md) | [v5.md](../v5.md), [Backend capability catalog](architecture/BACKEND_CAPABILITY_CATALOG.md) |
| Domain state and entity lifecycle | [Domain ownership/lifecycle map](architecture/DOMAIN_OWNERSHIP_AND_LIFECYCLE_MAP.md) | [Security/data lifecycle](engineering_playbook/SECURITY_AUTHORIZATION_AND_DATA_LIFECYCLE.md), relevant module blueprint |
| API adapter, uploads, streaming and status | [Frontend/backend contract recipes](engineering_playbook/FRONTEND_BACKEND_CONTRACT_RECIPES.md) | [Jobs/recovery playbook](engineering_playbook/OBSERVABILITY_JOBS_AND_RECOVERY.md) |
| Product IA and UX | [Webapp V5 product experience blueprint](product/WEBAPP_V5_PRODUCT_EXPERIENCE_BLUEPRINT.md) | [Product surface wireframes](product/COMPONENT_WIREFRAMES_AND_PRODUCT_SURFACES.md), [v5.md](../v5.md) |
| Knowledge/research/evidence UX | [Knowledge Research Workbench](product/KNOWLEDGE_RESEARCH_AND_EVIDENCE_WORKBENCH.md) | [RG-Q](RG-Q/QUALITY_TRUST_GOVERNANCE_GUIDE.md), [backend capability catalog](architecture/BACKEND_CAPABILITY_CATALOG.md) |
| Projects, missions and artifacts | [Projects/Missions/Artifacts blueprint](product/PROJECTS_MISSIONS_AND_ARTIFACTS_BLUEPRINT.md) | [Product capability dependency map](product/PRODUCT_CAPABILITY_DEPENDENCY_MAP.md) |
| New capability design | [Capability Module Frame](frames/CAPABILITY_MODULE_FRAME.md) | [Domain modules](modules/README.md), [decision trees](engineering_playbook/IMPLEMENTATION_DECISION_TREES.md), active prompt |

## Central resources
- [Grace Master Engineering Atlas](grace_plan/GRACE_MASTER_ENGINEERING_ATLAS.md) — whole-system architecture and roadmap map.
- [Code Library](code_library/README.md) — curated implementation codebooks.
- [AI Capability Library](ai_capability_library/README.md) — 30 separate builder-code resources; 23 unrun code-bearing patterns and seven proposal-only briefs.
- [Domain Modules](modules/README.md) — current/future capability blueprints.
- [Engineering Frames](frames/README.md) — reusable capability, contract, renderer and evidence templates.
- [Roadmap Engineering Field Manual](grace_plan/ROADMAP_ENGINEERING_FIELD_MANUAL.md) — whole-roadmap method.
- [Grace readiness gates](grace_plan/GRACE_PLAN_REFINEMENT_AND_READINESS_GATES.md).
- [Product surface wireframes](product/COMPONENT_WIREFRAMES_AND_PRODUCT_SURFACES.md).
- [Domain contracts/state machines](product/DOMAIN_MODULE_CONTRACTS_AND_STATE_MACHINES.md).
- [Renderer specifications](RG-R/RENDERER_COMPONENT_SPECS_AND_BLOCK_RECIPES.md).
- [Workspace module recipes](FE/WORKSPACE_MODULE_RECIPES_FE00_FE09.md).
- [Design system/accessibility](product/DESIGN_SYSTEM_COMPONENT_CATALOG_AND_ACCESSIBILITY.md).
- [End-to-end journeys](product/END_TO_END_JOURNEYS_AND_ACCEPTANCE_BLUEPRINTS.md).

## New central maps and playbooks
- [Live surface/backend map](architecture/WEBAPP_V5_LIVE_SURFACE_BACKEND_MAP.md).
- [RG-00 Universal Content Engine guide](RG-R/RG-00_UNIVERSAL_CONTENT_ENGINE_EXECUTION_GUIDE.md) — canonical content protocol, extraction provenance, renderer coverage, transforms, exports.
- [Backend capability catalog](architecture/BACKEND_CAPABILITY_CATALOG.md).
- [Domain ownership/lifecycle map](architecture/DOMAIN_OWNERSHIP_AND_LIFECYCLE_MAP.md).
- [Product capability dependency map](product/PRODUCT_CAPABILITY_DEPENDENCY_MAP.md).
- [Full-stack vertical slice playbook](engineering_playbook/FULL_STACK_VERTICAL_SLICE_PLAYBOOK.md).
- [Full-stack prompt template](templates/FULL_STACK_MASTER_BUILD_PROMPT.md).

## Specialist libraries
- [RG-I](RG-I/IMPLEMENTATION_PLAYBOOK.md): React convergence, domain boundaries and API/state recipes.
- [RG-R](RG-R/RENDERING_IMPLEMENTATION_AND_CONFORMANCE.md): block contract, streaming, security, accessibility, corpus and performance.
- [FE](FE/WORKSPACE_INTEGRATION_PLAYBOOK.md): workspace integration and FE-00–FE-09 recipes.
- [RG-Q](RG-Q/EVALUATION_TRUST_GOVERNANCE_PLAYBOOK.md): quality, claims/citations, actions and privacy.
- [Engineering playbooks](engineering_playbook/WORK_PACKAGE_EXECUTION.md): execution, contracts, decisions, tests, security, troubleshooting and release.
- [Future capabilities](FUTURE_CAPABILITIES/NEAR_FUTURE_CAPABILITY_REGISTER.md): candidates only.

## Reading and status rules
Read the smallest relevant set selected by the active prompt. The prompt outranks this catalog. Examples are illustrative until checked against current source, dependencies, real contracts, authorization and security. Templates are starting points, not mandates. A future-capability note never authorizes implementation.
