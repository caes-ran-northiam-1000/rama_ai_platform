# Workspace Module Recipes — FE-00 through FE-09

These recipes translate the Grace Plan's user outcomes into implementation modules. They are deliberately contract-first. The actual frontend tree may differ; inspect before adding folders or moving code.

## 1. FE-00 — Experience foundation

Shared responsibilities:
- one canonical shell and URL/surface model;
- shared API/auth/CSRF behavior;
- domain module boundaries;
- shared status/error/empty/loading primitives;
- design tokens and responsive navigation;
- account/scope isolation;
- command registry foundation;
- capability truth presentation;
- test utilities and guardrails.

Do not introduce a second shell, router, API client, query cache or global state architecture if the canonical app already has an equivalent.

## 2. FE-01 — Missions

Candidate module responsibilities:
- mission list/detail/read adapter;
- creation intent and validation;
- real lifecycle/status mapping;
- task timeline;
- cancel/stop workflow through existing owner;
- evidence and result references;
- artifact links;
- permission-aware action receipts.

Acceptance:
- list/detail/deep-link works with real authorization;
- unknown status is safely rendered;
- cancel distinguishes requested from confirmed;
- failure preserves state and user context;
- no duplicate scheduler or worker.

## 3. FE-02 — Agents

Candidate module responsibilities:
- agent discovery;
- capability catalog;
- connection/runtime status;
- permission scope;
- delegation request;
- handoff and execution history.

Acceptance:
- configured/connected/healthy/available/authorized are distinct;
- delegation uses existing mission/execution architecture;
- no false “online” or “ready” indicators;
- unavailable tools remain inspectable as unavailable.

## 4. FE-03 — Sources and Library

Candidate module responsibilities:
- source list/detail;
- upload and intake lifecycle;
- collection/resource scope;
- metadata and provenance;
- processing/reprocessing where supported;
- authorized download and deletion.

Acceptance:
- upload accepted vs processed vs indexed are separate;
- byte/metadata verification follows the actual contract;
- missing/forbidden assets degrade independently;
- deletion and retention semantics are honest;
- no duplicate asset store.

## 5. FE-04 — Research and evidence

Candidate module responsibilities:
- research run list/detail;
- run lifecycle;
- source collection and citations;
- claim/evidence relationships;
- conflict and gap display;
- report/artifact output.

Acceptance:
- source resolution and claim support are separately represented;
- no invented evidence status;
- claim-to-source links are stable;
- unsupported/unchecked claims remain explicit;
- quality evaluation is separate from UI renderer tests.

## 6. FE-05 — Knowledge and context

Candidate module responsibilities:
- scoped collections/notes/context;
- item list/detail/edit only where API exists;
- provenance, owner and visibility;
- retention/deletion actions only where supported.

Acceptance:
- account/project/conversation scope is explicit;
- memory, notes, source library and knowledge are not conflated;
- no frontend-only durable knowledge or second memory store;
- cross-scope isolation tested.

## 7. FE-06 — Compute and Engineering

Candidate module responsibilities:
- execution request form;
- environment and permission display;
- resource/time limits;
- output/log rendering;
- repository selection and diff inspection;
- patch preview/apply lifecycle;
- execution receipt.

Acceptance:
- server validates permission and scope;
- execution is isolated and resource-bounded;
- read-only previews cannot mutate;
- patch application has preview/confirm/receipt;
- failures do not claim work ran or patch applied.

## 8. FE-07 — Studio and outputs

Candidate module responsibilities:
- artifact discovery and detail;
- version navigation;
- editor/preview;
- save/reconcile/conflict behavior;
- export/format conversion;
- lineage and authorship display.

Acceptance:
- save results reflect backend state;
- user edits survive recoverable errors;
- concurrent changes are not silently overwritten;
- exports are actually supported and preserve attribution;
- artifact identity and versions remain stable.

## 9. FE-08 — Home, search and cross-platform UX

Candidate module responsibilities:
- home/continue-work dashboard;
- unified authorized search;
- command palette projection;
- keyboard shortcut help;
- responsive/PWA behavior;
- settings and account experience;
- admin entry points subject to server roles.

Acceptance:
- home contains only real authorized data;
- search authorization filtering is server-side;
- commands reuse domain operations;
- shortcuts respect IME/focus;
- offline mode does not leak private cache or queue consequential actions silently;
- PWA updates preserve drafts and unsaved work.

## 10. FE-09 — Integrated acceptance

End-to-end journeys should connect:
1. Ask → cite sources → inspect evidence → export answer.
2. Upload → processing → indexed source → research use.
3. Research → claims/evidence → report → edit → export.
4. Mission → delegation → observed progress → result → artifact.
5. Engineering request → inspect scope → preview diff → confirm patch → receipt.
6. Account switch/logout → no prior-account private data visible.
7. Narrow-screen conversation → accessible rich blocks → usable composer.

For each journey:
- define the user outcome;
- record the real backend contracts;
- include success and failure states;
- test permissions and scope;
- retain deterministic evidence;
- report blocked capabilities separately.

## 11. Shared workspace page composition

```tsx
// Conceptual composition only; use the existing shell and primitives.
function WorkspacePage() {
  return (
    <WorkspaceFrame>
      <WorkspaceHeader
        title="Domain title"
        scope={<ScopeLabel />}
        readiness={<CapabilityState />}
        primaryAction={<SupportedPrimaryAction />}
      />
      <WorkspaceFeedback />
      <WorkspaceMain>
        <DomainContent />
      </WorkspaceMain>
      <WorkspaceActivity />
    </WorkspaceFrame>
  );
}
```

## 12. Workspace review scorecard

| Dimension | Review question |
|---|---|
| User outcome | Can the user complete the intended task? |
| Contract | Is every operation grounded in a real backend contract? |
| State | Is durable state backend-owned? |
| Authorization | Does the server enforce scope and access? |
| Lifecycle | Are queued/running/terminal states truthful? |
| Failure | Are errors actionable and recoverable where safe? |
| Trust | Is provenance/evidence visible where relevant? |
| Rendering | Does the shared registry render rich content consistently? |
| Accessibility | Can the critical journey be completed by keyboard/screen reader? |
| Responsive | Does the primary task work on mobile/tablet? |
| Evidence | Are focused tests and exact artifacts recorded? |

A workspace is not complete because its cards look finished. It is complete when its user outcome works through the real system and its limits are explicit.
