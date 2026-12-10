# Rama V5 — Engineering Help Guide


> **Repository classification:** Engineering/product reference. It describes evidence and guidance but does not authorize implementation. **Scope:** Current-state, architecture, code-pattern, or product-design reference material.

**Purpose:** the version-controlled engineering knowledge base for the Master Architect and designated implementation engineer: architecture maps, current state, code patterns, module blueprints, implementation frames, tests, troubleshooting and acceptance evidence.

## Authority

- Parent master plan: [v5.md](../v5.md) (master plan doc removed 2026-11-29; remaining-work register lives there) defines product intent, strategic architecture and phases.
- First daughter execution plan: [v5.md](../v5.md) translates the master into current delivery workstreams.
- The active Master Build Prompt authorizes implementation; Help Guide resources do not expand scope.

## Active build prompt

- Prompt 09 and its Prompt 09.1/09.2 corrections are accepted by MA; Prompt 10 is not authorized.
- [GRACE MASTER BUILD PROMPT 08 — Knowledge & Research Workbench](grace_plan/GRACE_MASTER_BUILD_PROMPT_08.md) — prior build and completion pass.
- [GRACE MASTER BUILD PROMPT 07 — FE-03.1 Sources & Library](grace_plan/GRACE_MASTER_BUILD_PROMPT_07.md) — delivered starting slice.

## Start here
1. [CURRENT_STATE.md](CURRENT_STATE.md) — current checkpoint, accepted work, pending review and blockers.
2. [Grace Master Engineering Atlas](grace_plan/GRACE_MASTER_ENGINEERING_ATLAS.md) — whole product, architecture and resource map.
3. [RESOURCE_CATALOG.md](RESOURCE_CATALOG.md) — navigate by engineering task.
4. [Architecture map](architecture/FRONTEND_AND_BACKEND_MAP.md) — inspect source paths before cross-layer work.
5. Read the active Master Build Prompt and only the relevant companion resources.

## Engineering knowledge system

### New full-stack and product-design resources
- [Live frontend/backend surface map](architecture/WEBAPP_V5_LIVE_SURFACE_BACKEND_MAP.md).
- [Backend capability catalog](architecture/BACKEND_CAPABILITY_CATALOG.md).
- [Domain ownership and lifecycle map](architecture/DOMAIN_OWNERSHIP_AND_LIFECYCLE_MAP.md).
- [Webapp V5 product experience blueprint](product/WEBAPP_V5_PRODUCT_EXPERIENCE_BLUEPRINT.md).
- [Knowledge, Research and Evidence Workbench](product/KNOWLEDGE_RESEARCH_AND_EVIDENCE_WORKBENCH.md).
- [Projects, Missions and Artifacts blueprint](product/PROJECTS_MISSIONS_AND_ARTIFACTS_BLUEPRINT.md).
- [Product capability dependency map](product/PRODUCT_CAPABILITY_DEPENDENCY_MAP.md).
- [Full-stack vertical slice playbook](engineering_playbook/FULL_STACK_VERTICAL_SLICE_PLAYBOOK.md).
- [Frontend/backend contract recipes](engineering_playbook/FRONTEND_BACKEND_CONTRACT_RECIPES.md).
- [Security and data lifecycle](engineering_playbook/SECURITY_AUTHORIZATION_AND_DATA_LIFECYCLE.md).
- [Jobs and recovery](engineering_playbook/OBSERVABILITY_JOBS_AND_RECOVERY.md).
- [Full-stack delivery/review standard](engineering_playbook/FULL_STACK_DELIVERY_AND_REVIEW_STANDARD.md).
- [Full-stack Master Build Prompt template](templates/FULL_STACK_MASTER_BUILD_PROMPT.md).
- Webapp V5 proposed changes (doc removed; see v5.md) — product/design assessment, not an active implementation prompt.

- [Code library](code_library/README.md) — reusable frontend/backend/protocol/agent/research/rendering/testing patterns.
- [AI Capability Library](ai_capability_library/README.md) — 30 individually curated resources from builder_codes2.md (23 unrun code patterns + 7 proposal-only briefs).
- [Domain modules](modules/README.md) — current and future capability blueprints.
- [Reusable frames](frames/README.md) — contract, capability, renderer and evidence templates.
- [Roadmap Engineering Field Manual](grace_plan/ROADMAP_ENGINEERING_FIELD_MANUAL.md) — whole-system method and dependency logic.
- [Grace Plan readiness gates](grace_plan/GRACE_PLAN_REFINEMENT_AND_READINESS_GATES.md) — capability truth and contract/workspace readiness.
- [Product surface wireframes](product/COMPONENT_WIREFRAMES_AND_PRODUCT_SURFACES.md).
- [Domain contracts and state machines](product/DOMAIN_MODULE_CONTRACTS_AND_STATE_MACHINES.md).
- [Renderer specifications](RG-R/RENDERER_COMPONENT_SPECS_AND_BLOCK_RECIPES.md).
- [Workspace module recipes](FE/WORKSPACE_MODULE_RECIPES_FE00_FE09.md).
- [Design system and accessibility](product/DESIGN_SYSTEM_COMPONENT_CATALOG_AND_ACCESSIBILITY.md).
- [End-to-end journeys](product/END_TO_END_JOURNEYS_AND_ACCEPTANCE_BLUEPRINTS.md).

## Specialist phase guides
- RG-I: React convergence, domain boundaries, API/state recipes.
- RG-R: block contracts, renderer cookbook, streaming/resilience, security/accessibility/i18n, corpus/performance/release.
- FE: workspace build and integration playbooks, FE-00–FE-09 recipes.
- RG-Q: claims/citations, action safety, privacy, evaluation and governance.
- RG-00: Universal Content Engine — canonical blocks, extraction provenance, renderer coverage, transforms, production exports.
- Engineering playbooks: work-package execution, contract discovery, ADR/change control, testing/evidence, security, troubleshooting and release.
- FUTURE_CAPABILITIES: candidate register only.

## Current implementation state
Prompt 07 is accepted as a bounded Sources slice. Prompt 08 has been accepted and closed by MA. Prompt 09's Durable Projects Workbench, including the Prompt 09.1 and 09.2 corrections, is accepted by MA on `cathy_700`; `main` remains unchanged. The three historical documents are now preserved under the tracked root `archive/` directory. Prompt 10 is not authorized. See CURRENT_STATE.md and progress.md for evidence and limitations.

## Authority and scope
- rama_v5.md is the parent master plan for product intent and strategic architecture; v5.md is its first daughter execution roadmap.
- The active Master Build Prompt alone authorizes current implementation.
- progress.md records implementation and evidence.
- help_guide explains how to execute; it does not authorize future work or override a prompt.
- If a guide conflicts with the prompt or source, report the mismatch.

## Repository invariants
- Repository: ranukeshrajsah/rama_main_2026_002; integration branch: `main`; active Prompt 09.2 working branch: `cathy_700`.
- Canonical V5 frontend: rama-platform/frontend.
- Backend: rama-platform/backend/rama_server.
- Frozen V4 archive: root _old_web_app_v4 — never modify.
- No second active frontend, renderer, asset store, scheduler, queue, worker pool, runtime or permission system.
- Right contextual panel remains disabled until real contracts are ready.
- Backend owns durable domain state and authorization.

## Evidence vocabulary
**Reported** = engineer reports it. **Source-verified** = code/diff supports it. **Test-verified** = named command passed in stated environment. **Browser-verified** = real journey passed on stated build/backend. **Blocked** = missing dependency/contract/permission. **Deferred** = intentionally outside slice. **Accepted** = explicit MA decision.

Do not convert reported tests into independently verified evidence or treat example code as existing APIs.

## Maintenance
Refresh branch/head, source paths/SHAs, OpenAPI contracts, package scripts and feature flags before substantial work. Prefer the shortest relevant reading set. Update affected resources when contracts change.

---

*Last updated: 2026-11-27*
