# Webapp V5 — Product Experience Blueprint

**Product direction:** a calm, sophisticated research and work environment—not a crowded admin dashboard.  
**Canonical implementation:** rama-platform/frontend.  
**Strategic authority:** rama_v5.md. Operational sequencing: docs/grace_plan.md.  
**Status:** design guidance grounded in current code and backend capability; future work still requires a Master Build Prompt.

## 1. Product model

Rama should feel like one continuous work environment with a few clear modes:

- **Think:** conversation, exploration, reasoning and quick questions.
- **Research:** gather authorized sources, inspect evidence, run missions and produce reports.
- **Organize:** projects, notes, context, decisions and durable work.
- **Create:** documents, charts, code, media and other artifacts.
- **Operate:** observe long-running work, agents, approvals and system health at the right permission level.

Do not expose every backend router as a navigation item. Backend capability is infrastructure; the user sees a coherent task-oriented workspace.

## 2. Recommended information architecture

Keep the existing one-registry route architecture. The target primary navigation should be concise:

1. Home — resume work and meaningful next actions.
2. Chat — conversational entry point.
3. Projects — outcomes, plans and deliverables.
4. Sources / Library — intake, collections and documents.
5. Research — durable research missions and reports.
6. Studio — creation and specialist workbench, only after its tabs are connected to real services.
7. Activity — user-visible history and execution notifications.

Operations, Admin and Settings belong in a quieter secondary area or command/navigation overflow according to role. Search should be a global command/search entry rather than competing with primary work modes, once a real cross-domain search contract exists.

This is a design target, not an immediate mandate to reorder routes during Prompt 08. Preserve deep links and the single registry.

## 3. Shell and layout

- Keep the shell quiet: consistent sidebar, restrained top bar, central work canvas, optional contextual panel only when its contracts are ready.
- The right panel remains disabled until it has a complete data, permission, routing, resize, mobile and persistence design.
- On desktop, use a stable content width and clear page hierarchy; do not stretch every form across the whole viewport.
- On mobile, convert side-by-side list/detail layouts into a list-to-detail navigation pattern with back behavior and preserved selection.
- Use one consistent spacing, typography, border, radius and status system. Do not introduce a new visual language per workspace.
- Use restrained color. Reserve strong status colors for meaningful state; avoid decorative badges and dashboard noise.
- Every screen should have one primary action and a clear secondary action hierarchy.

## 4. Home should be a launchpad, not a vanity dashboard

Current Home computes several cards from AppStore arrays and shows Sources as a chat destination. The future Home should answer:
- What was I working on?
- What needs my attention?
- What is running or blocked?
- What can I resume?
- What useful next action is available?

Prefer compact sections: resume, active work, recent research, recent sources/documents, project milestones and notifications. Counts must come from real backend summaries or be omitted. Every item navigates to the actual entity.

## 5. Surface design targets

### Chat
A focused conversation canvas with robust streaming, interruption, retry, attachments, source/citation inspection and artifact creation. Keep the composer predictable. Advanced controls should be progressive disclosure, not a permanent cockpit.

### Projects
Project overview should be outcome-first: objective, current status, next milestone, open tasks, decisions, risks and deliverables. Each element must be backed by its domain API. Until then, clearly mark it as draft/local or do not offer durable controls. Project detail should be a coherent workspace, not six empty tabs.

### Sources and Library
Treat intake and knowledge as related but distinct:
- Sources: register, browse, inspect, capture, import and monitor processing.
- Library: collections, documents, previews, search, versions and asset inspection.
A user should understand the difference between a registered source and a searchable document. Use explicit collection scope.

### Research
Make mission creation and mission execution visibly separate. Show the selected corpus before running. A report should read like a report—not raw JSON—with a summary, sections, citations, limitations and verification status where the backend provides them. Show progress from persisted mission/step state. Do not invent percentages.

### Studio
The current Studio has a randomized illustrative graph and local-state missions/reports/tags/memory interactions. These are prototype behaviors, not durable backend graph or report capabilities. Future Studio should become a true creation and synthesis space: document authoring, chart/report composition, reviewed knowledge relationships and media tools. Each tab should be backend-connected before it is presented as durable.

### Operations
Separate member-facing work progress from administrator-only platform health. A normal user should see their mission/job state, approval requests and failures—not raw fleet diagnostics or other users' tasks.

### Activity
Show user-relevant actions and outcomes, with links back to the object. Keep audit/security logs in privileged Admin/Operations views.

## 6. Design system behavior

- Build on existing CSS variables and shared components before adding new tokens.
- Status labels should be consistent and text-first; color is supplementary.
- Empty states explain the next useful action.
- Loading states preserve layout and selection.
- Errors distinguish session expiry, permission, feature-off, validation, conflict, network and server failure.
- Destructive or consequential actions require clear scope and confirmation.
- Use semantic headings, labels, keyboard navigation, focus visibility, screen-reader status announcements and responsive interaction.
- Do not use random/sample data in a production surface. If an illustrative example is useful, label it unmistakably as an example.

## 7. Visual and interaction quality bar

A polished Rama workspace should:
- prioritize content over chrome;
- use calm typography and generous but efficient spacing;
- keep lists scannable and detail panes readable;
- show metadata only when it helps a decision;
- keep the primary action easy to find;
- support keyboard and touch;
- preserve deep links, browser back/forward and refresh;
- recover from network interruption without losing durable state;
- never present a local draft as a saved artifact.

## 8. Implementation order

1. Finish Prompt 08's real Sources/Library/Research integration.
2. Use the real journeys to refine Home and navigation.
3. Connect Projects to durable project/task/decision/risk/milestone contracts.
4. Replace prototype Studio behaviors with actual context, evidence, artifact and report services.
5. Deliver user-scoped Operations/Activity projections.
6. Only then consider broader compute, engineering, learning and personalization surfaces.

The design target should guide complete full-stack prompts, not trigger an unsolicited frontend-only redesign.
