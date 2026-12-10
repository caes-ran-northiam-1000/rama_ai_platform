# Architecture Decisions and Change Control

## When an ADR is useful
Record decisions affecting persisted/public schemas, auth/privacy/sandbox, dependencies with material cost, routes/state ownership, execution lifecycle, renderer formats, caching, deployment, migration or rollback. Avoid ADR ceremony for trivial reversible details.

## Workflow
1. State the problem/user outcome.
2. Record verified current architecture.
3. Compare viable options including reuse/no dependency.
4. Assess security, accessibility, performance, maintainability, migration and operations.
5. Choose and explain.
6. Record consequences, tests and rollback.
7. Obtain MA approval for scope/architecture changes.
8. Update source maps and registers after implementation.

## Single-source registries
Maintain authoritative registers for surfaces/routes, backend contracts, content blocks/renderers, feature capabilities, golden corpus, risks and ADRs. Do not hand-maintain duplicate copies.

## Migration rules
Use additive adapters; preserve old routes/data until equivalent behavior is proven; make migrations idempotent; search all references before deletion; define rollback before irreversible changes; coordinate frontend/backend schema compatibility.

## Dependency evaluation
For every candidate library: inspect package/lockfile, existing equivalents, maintenance, license, security posture, compatibility, bundle/runtime cost and representative corpus behavior. Examples in `claus.md` are candidates, not mandates.

## ADR states
Proposed / Accepted / Superseded / Rejected. Proposed does not authorize implementation.
