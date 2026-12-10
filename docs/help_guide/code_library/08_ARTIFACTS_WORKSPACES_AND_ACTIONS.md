# 08 — Artifacts, Workspaces and Actions

## 1. Workspace composition
Every workspace answers: where am I and what scope? What can I do? What is current status? What is the main work area? Where are provenance/evidence? What happens when data is empty, partial, forbidden, unavailable or stale? What persists when I return?

Do not create an isolated page with its own API, cache, renderer or domain database.

## 2. Readiness ladder
~~~text
journey mapped → backend owner → contract confirmed → real data readable
 → supported mutation → provenance/permissions → shared nav/renderer/responsive UX
 → focused evidence accepted
~~~
Read-only may be a valid interim state; label it honestly.

## 3. Action lifecycle
~~~text
draft → validate → preview → confirm → submit
 → accepted/queued → running → completed → receipt + reconciliation
~~~
Rejected, forbidden, failed, cancelled, interrupted, conflict and unavailable are separate outcomes when supported by contract.

## 4. Preview and undo
Show target, scope, effects, cost/impact only when reliable, permissions and reversibility. Confirm consequential actions. Re-authorize on backend execution. Offer undo only when a real inverse/rollback and window exist.

## 5. Artifact lifecycle
Define owner/scope, source run/mission, version, format/media type, timestamps, edit ownership, export permission, retention and deletion. Browser-local draft is not saved.

## 6. FE module map
| Package | Frontend | Backend discovery |
|---|---|---|
| FE-00 | shell, navigation, API, readiness | auth/session, capability discovery |
| FE-01 | objective, task graph, progress, result | mission service, Sydney jobs, owner |
| FE-02 | agent catalog, permissions, handoffs | AgentRuntime, profiles, tools |
| FE-03 | upload/capture, processing, library | intake, asset, parsing/indexing, ACL |
| FE-04 | research run, sources, claims | retrieval, pipeline, citation |
| FE-05 | knowledge/context/memory | durable owner, scope, retention |
| FE-06 | compute/engineering previews | existing compute/repo service, authz |
| FE-07 | report/editor/version/export | artifact owner, version, export |
| FE-08 | Home/search/command/mobile/PWA | search/capability/account contracts |
| FE-09 | integrated journeys/release | cross-layer evidence |

## 7. Interaction recipes
Select-and-ask preserves selected text/source identity. Branch/compare needs backend branch/version identity. Search filters are server-enforced. Export uses actual endpoint/content type. Share needs ACL contract. Runnable code needs isolated execution. OCR needs processing lifecycle. Memory needs transparent scoped policy. Offline must not silently queue consequential actions.

## 8. Acceptance
Test route, real data, authorization, empty/partial/error, confirmation, reload durability, mobile, accessibility, provenance, cross-account isolation and real backend journey. A beautiful mock is not a completed workspace.
