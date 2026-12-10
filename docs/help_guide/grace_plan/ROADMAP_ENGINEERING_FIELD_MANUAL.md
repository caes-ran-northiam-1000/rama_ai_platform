# Rama V5 Roadmap Engineering Field Manual

**Purpose:** a working map for learning the whole Grace Plan before an assignment arrives.  
**Authority:** the Grace Plan defines destination and sequence; the current Master Build Prompt alone authorizes implementation.  
**Audience:** Kevin and the Master Architect.  
**Status:** preparatory reference; refresh source facts before each use.

## 1. The product as one system

Rama is one user-facing system with three promises:

- **Render:** answers, sources, execution state and artifacts are readable, rich, responsive and accessible.
- **Trust:** identity, scope, evidence, provenance, uncertainty, permissions and limitations are inspectable.
- **Act:** users can create, delegate, compute, engineer, edit and export through real backend capabilities.

The user journey is not a collection of unrelated pages. It is a loop:

`Intent → Context/Sources → Research or Mission → Evidence/Execution → Rendered Result → User Action → Durable Artifact`

A capability is only real when its entire path is real: UI → typed client → authenticated backend contract → domain service → durable owner → returned status/result → renderer → evidence and authorization checks.

## 2. Architecture invariants — memorize these

1. `rama-platform/frontend` is the only active V5 frontend. Root `_old_web_app_v4` is frozen.
2. Existing backend services, persistence and automatic mission progression remain authoritative.
3. Do not introduce a second scheduler, worker, runtime, queue, renderer, asset store, permission system or frontend durable domain state.
4. Backend authorization is decisive. A hidden button is not authorization.
5. Durable entities live on the backend. Frontend owns transient interaction, local drafts and explicit user preferences only.
6. Capability availability, user authorization and runtime readiness are separate dimensions.
7. Right contextual panel stays disabled until its contracts and data flows are real.
8. No fabricated success, health, progress, citations, costs, evidence, undo or persistence.
9. Keep accepted rich-content and Markdown fallback behavior while evolving contracts.
10. Do not expose private chain-of-thought; expose sources, actions, concise rationale and uncertainty.
11. Build one coherent vertical slice at a time; keep it buildable and test proportionately.
12. Devin/Kevin implementation status is not MA acceptance. Evidence and product acceptance are separate.

## 3. Roadmap at a glance

| Track | Destination | Key outputs | Readiness question |
|---|---|---|---|
| RG-D.2 | Multimodal baseline | Accepted asset retrieval/rendering lifecycle | Is a new defect evidenced, or is closure accepted? |
| RG-I | App convergence | One shell, typed routes, domain boundaries, real API/state ownership, design system, composer/uploads | Is the canonical app coherent and connected to real contracts? |
| RG-R R1–R8 | Rendering excellence | Versioned blocks, renderers, streaming, resilience, security, accessibility, corpus, performance | Can every block be safely rendered, replayed, tested and degraded? |
| FE-00–09 | Integrated workspaces | Missions, agents, library, research, knowledge, compute/engineering, studio, home/cross-platform, integrated acceptance | Does each user journey use real services and truthful states? |
| RG-Q | Continuous trust/quality | Evaluation, citation fidelity, inspector, edits/versioning, safe actions, telemetry, flags, governance, privacy, cost, resilience | Can the product prove correctness, safety and control? |

RG-D.2.8 is accepted for its stated in-scope closure. Do not reopen it without new evidence. RG-I.0 was the active assignment at the last recorded checkpoint; inspect the live branch and `progress.md` before relying on that status.

## 4. Dependency logic

- RG-I.0 establishes route/shell composition. Later RG-I slices should not destabilize it.
- RG-I domain boundaries and API/state ownership make FE integration repeatable.
- RG-R foundations begin during RG-I, but renderer depth advances when contracts and workspace needs are clear.
- FE-00 supplies shared experience foundations; FE-01–09 are vertical user outcomes, not permission to build all domains at once.
- RG-Q gates apply continuously to every track.
- Integrated release acceptance follows real end-to-end journeys on exact candidate SHAs.

Do not make the roadmap a waterfall. Parallelize discovery, corpus preparation, API contract documentation and independent design-system work only when they do not create competing edits or hidden dependencies.

## 5. Capability truth model

Use separate axes rather than one vague "enabled" boolean:

- **Availability:** available / preview-only / read-only / unavailable / unsupported.
- **Authorization:** permitted / forbidden / scope-mismatch / unknown.
- **Runtime:** ready / starting / degraded / offline / failed / unknown.
- **Lifecycle:** queued / running / waiting / succeeded / failed / cancelled / interrupted — only if the backend contract defines these values.

Never derive one axis from another. Example: a feature can be available but the current user forbidden; permitted but runtime offline; read-only while a write flag is disabled.

## 6. The repeatable engineering method

### Discover
- Read current branch/head, Grace Plan, active prompt, ledger and smallest relevant guide set.
- Search current source for route, component, service, schema, tests and all references.
- Identify the durable owner, auth boundary, data scope and existing lifecycle.
- Inspect exact package versions, scripts, feature flags and deployment topology.

### Model
- State the user outcome and the smallest complete vertical slice.
- Write a contract table: operation, method/path, request/response schema, auth, scope, status, errors, idempotency, pagination, flag, owner.
- Define loading/empty/partial/unavailable/forbidden/error/success behavior.
- Record decisions that change protocol, ownership, persistence, security or dependency strategy.

### Build
- Extend the canonical app and existing service; no parallel runtime.
- Type data at the boundary; validate untrusted payloads at runtime.
- Keep durable state on the backend; keep local state scoped and transient.
- Reuse shared renderers and interaction patterns.
- Keep unsupported dependencies visible and honest.

### Prove
- Unit/contract tests for pure logic and schemas.
- Integration tests for service/API and auth.
- Browser tests for real user journeys against FastAPI serving production dist.
- Security, accessibility and performance checks appropriate to the change.
- Record exact commands, exit codes, environment, SHAs, artifacts and limitations.

### Close
- Update `progress.md` with evidence, not adjectives.
- Separate implemented, tested, browser-verified, blocked and MA-accepted.
- Stop for MA review. Do not self-authorize the next phase.

## 7. Vertical-slice definition

A slice is not complete when a component exists. It is complete when:

1. A user can reach it through the canonical route.
2. The visible capability maps to an existing authorized backend contract.
3. Request/response data is typed and validated.
4. Scope and identity are enforced server-side.
5. All meaningful states are represented.
6. Mutations have safe confirmation and clear receipts where needed.
7. The result is rendered with provenance and accessible semantics.
8. Reload/revisit behavior matches backend durability.
9. Focused tests and real browser evidence pass.
10. The ledger names remaining limitations and exact evidence.

## 8. Evidence vocabulary

- **Reported:** engineer says it happened; evidence not yet inspected.
- **Source-verified:** code/diff supports the claim.
- **Test-verified:** named command passed in stated environment.
- **Browser-verified:** real user journey passed on stated build/backend.
- **Blocked:** missing credential, contract, permission, service or decision.
- **Deferred:** intentionally not in this slice.
- **Accepted:** MA has reviewed the relevant evidence and accepts the scope.

A green build proves buildability, not product correctness.

## 9. How to use this manual

Before a new prompt, Kevin should study this manual and only the relevant phase cookbook. The MA will select the reading set in each prompt. Do not study every file for every small change. The active prompt remains the scope boundary.
