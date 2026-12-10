# FE-00 to FE-09 — Workspace Integration Playbook

## Repeatable recipe
1. Define user outcome and route/surface.
2. Discover actual backend contract and authorization.
3. Record endpoint/entity/status/flag dependencies.
4. Derive types from actual schema.
5. Define account/scope-aware data access and invalidation.
6. Implement loading, empty, partial, unavailable, forbidden, error and success states.
7. Compose shared design-system and renderer components.
8. Add focused tests and real-backend browser journey.
9. Add visual/accessibility/security tests where relevant.
10. Record evidence and limitations in `progress.md`.

## Package map
| Package | User outcome | Critical rule |
|---|---|---|
| FE-00 | Shell, navigation, API, design system | One shell; RG-I foundation |
| FE-01 | Missions lifecycle | Reuse existing progression; backend status only |
| FE-02 | Agents/capabilities/handoffs | Health only when measured/reported |
| FE-03 | Sources/Library | Provenance and backend ingestion lifecycle |
| FE-04 | Research/evidence | Claim-source links must be grounded |
| FE-05 | Knowledge/context/notes | Show scope and why item is in context |
| FE-06 | Compute/engineering | Authorization, isolation, diff review |
| FE-07 | Studio/artifacts | Backend versions, lineage and permissions |
| FE-08 | Home/search/mobile/PWA/settings/admin | Search real or unavailable; no private API cache |
| FE-09 | Integrated acceptance | Exact candidate SHAs and end-to-end evidence |

## State and mutation rules
Do not invent lifecycle names or progress. Derive status from backend models. Poll only while nonterminal and at bounded intervals; stop on terminal/unmount/account change. Prefer streams only where real contract exists. Consequential actions require plain-language effect summary and explicit confirmation. Undo only when backend supports real reversibility.

## Domain discovery questions
Missions: retries/cancel/idempotency/terminal states? Agents: authoritative health and freshness? Library: ingestion/provenance/dedup/deletion? Research: passage support and verification? Knowledge: scope/read-write? Compute: isolation/resource/network limits? Engineering: dry-run/approval/rollback? Studio: artifact version/lineage/export? Search: permissions/pagination? PWA: what can work offline without private cache?

Missing contract => truthful unavailable/read-only state and dependency entry. No local fake entities, progress, health, citations or mission state.
