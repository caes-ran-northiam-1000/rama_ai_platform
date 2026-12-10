# Component Wireframes and Product Surface Blueprints

**Purpose:** reusable product-design reference for FE-00–FE-09 and RG-Q.  
**Status:** conceptual wireframes, not a claim that these screens or routes already exist.  
**Rule:** map each design to the current canonical route/shell and real backend capability before implementation.

## 1. Global application frame

Desktop concept:

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ Rama mark   Current surface / scope                  Search   Help  Account │
├──────────────┬───────────────────────────────────────────────────────────────┤
│ PRIMARY NAV  │ WORKSPACE HEADER                                              │
│              │ Title · scope · readiness · primary action                   │
│ Home         ├───────────────────────────────────────────────────────────────┤
│ Chat         │                                                               │
│ Missions     │ MAIN WORK AREA                                                │
│ Agents       │ conversation / list-detail / editor / research / output      │
│ Library      │                                                               │
│ Research     │                                                               │
│ Knowledge    │                                                               │
│ Compute      │                                                               │
│ Studio       │                                                               │
│ Activity     │                                                               │
│              │                                                               │
│              ├───────────────────────────────────────────────────────────────┤
│              │ contextual status / activity / responsive secondary actions │
└──────────────┴───────────────────────────────────────────────────────────────┘
```

The right contextual panel remains disabled until its backend contract is ready. The conceptual layout above does not authorize enabling it. On narrow screens, navigation becomes a deliberate drawer/tab pattern; the main task remains first.

## 2. Home / command center — FE-08

```text
┌────────────────────────────────────────────────────────────┐
│ Good morning / Welcome back                                 │
│ What would you like to accomplish?                           │
│ [ Ask Rama… __________________________________________ ]     │
│ [Attach] [Choose source] [Research] [Create mission]         │
├────────────────────────────────────────────────────────────┤
│ CONTINUE                                                    │
│ [Conversation] [Mission] [Draft/artifact]                   │
├────────────────────────────────────────────────────────────┤
│ WORK IN PROGRESS                                             │
│ Mission title        Real status       Updated   Open       │
│ Research run         Waiting/Running   …         Inspect    │
├────────────────────────────────────────────────────────────┤
│ RECENT OUTPUTS                                               │
│ Report · Code artifact · Source collection                  │
└────────────────────────────────────────────────────────────┘
```

Design rules:
- Show only real recent items from authorized backend data.
- Do not manufacture activity, progress or suggestions that imply work is underway.
- Empty state should offer a clear first action without fabricated examples that look like real user data.
- Personalization and recommendation rows are optional; omit them until reliable data exists.

## 3. Chat — universal entry and working surface

```text
┌────────────────────────────────────────────────────────────┐
│ Conversation title                         [⋯] [New chat]   │
├────────────────────────────────────────────────────────────┤
│ USER                                                         │
│ Question / request                                           │
│                                                              │
│ RAMA                                                         │
│ Answer text, streamed progressively                          │
│ [source 1] [source 2] [Why this answer?]                      │
│ ┌──────────── rich block / chart / code / table ──────────┐  │
│ └─────────────────────────────────────────────────────────┘  │
│ [Copy] [Edit] [Regenerate] [Feedback]                         │
│                                                              │
│ execution summary / interrupted / cancelled / failed state  │
├────────────────────────────────────────────────────────────┤
│ [ + ] [ Message Rama…____________________________ ] [Send]  │
│ Context: conversation / project / selected sources          │
└────────────────────────────────────────────────────────────┘
```

Core interactions:
- Composer: IME-safe Enter behavior, multiline editing, attachment lifecycle, clear pending state and accessible send/stop control.
- Message: stable identity, actions scoped to the message, copy feedback, edit/regenerate only where backend lifecycle supports them.
- Rich blocks: one shared registry; each block has independent failure containment.
- Sources: citations open the correct source identity/version; do not invent missing provenance.
- Streaming: distinguish generating, interrupted, stopped, failed and completed.
- Scroll: preserve reader position; offer “jump to latest” when the user is not at bottom.
- Mobile: composer remains reachable, controls do not obscure content, code/table blocks scroll independently.

## 4. Missions — FE-01 (execution workspace)

```text
┌────────────────────────────────────────────────────────────┐
│ Missions                                  [Create mission]   │
├────────────────────────────────────────────────────────────┤
│ [All] [Running] [Needs attention] [Completed] [Failed]       │
│ Search/filter                                                │
├────────────────────────────────────────────────────────────┤
│ Mission objective        Status     Owner/agent   Updated    │
│ Research market          Running    …             …          │
│ Prepare report           Review     …             …          │
├────────────────────────────────────────────────────────────┤
│ DETAIL (selected mission)                                    │
│ Objective · scope · permissions · status                     │
│ Steps / task timeline                                        │
│ Evidence and source links                                    │
│ Results and artifacts                                        │
│ [Cancel] [Review result] [Open artifact]                      │
└────────────────────────────────────────────────────────────┘
```

Mission detail should distinguish:
- mission state from individual task state;
- planned steps from actually executed steps;
- waiting, running, blocked, retrying, completed, cancelled and failed;
- agent assignment from agent health;
- generated artifact from verified/accepted outcome.

Cancellation is a consequential action: preview effects, confirm, invoke the existing mission owner, reconcile authoritative status, and show a receipt. Do not build a new scheduler or execution engine.

## 5. Agents — FE-02

```text
┌────────────────────────────────────────────────────────────┐
│ Agents                                                      │
├────────────────────────────────────────────────────────────┤
│ Agent / role     Capability     Connection     Availability │
│ Research         …              …              Ready         │
│ Engineering      …              …              Degraded      │
├────────────────────────────────────────────────────────────┤
│ Agent detail                                                │
│ Purpose · supported tools · permission scope                │
│ Current health / last observed                              │
│ Delegation history · handoffs · resulting mission            │
│ [Delegate]                                                   │
└────────────────────────────────────────────────────────────┘
```

Do not equate configured, connected, authorized, healthy and available. A delegate action must use the existing execution architecture and show the actual scope/permissions before dispatch.

## 6. Sources and Library — FE-03

```text
┌────────────────────────────────────────────────────────────┐
│ Sources & Library                         [Add source]       │
├────────────────────────────────────────────────────────────┤
│ [Files] [Web] [Collections] [Recent]                         │
│ Search · filters · source status                              │
├────────────────────────────────────────────────────────────┤
│ Source title          Type      Processing     Added         │
│ Research paper        PDF       Indexed        …             │
│ Web article           URL       Processing     …             │
├────────────────────────────────────────────────────────────┤
│ Source inspector                                              │
│ Original identity / owner / scope / version                   │
│ Processing lifecycle / extracted metadata                     │
│ Citations and downstream references                           │
│ [Open] [Reprocess if supported] [Remove if supported]         │
└────────────────────────────────────────────────────────────┘
```

Upload lifecycle: selected → validated → uploading → received → processing → indexed/failed. The frontend must not claim indexed when the backend only accepted bytes. Preserve retry semantics and content-address behavior already established by the backend.

## 7. Research and evidence — FE-04

```text
┌────────────────────────────────────────────────────────────┐
│ Research                                                   │
│ Question / objective                         [Start research]│
├────────────────────────────────────────────────────────────┤
│ Research run history                                         │
├────────────────────────────────────────────────────────────┤
│ Active run                                                   │
│ Progress and actual steps                                    │
│ Sources gathered                                             │
│ Claims / evidence map                                        │
│ Conflicts, gaps and uncertainty                              │
│ Final synthesis                                              │
│ [Inspect source] [Compare run] [Export report]               │
└────────────────────────────────────────────────────────────┘
```

A source list is not proof that every claim is supported. Separate source provenance, claim linkage, verification status and answer-quality evaluation. Expose conflicts and missing evidence instead of flattening them into false certainty.

## 8. Knowledge and context — FE-05

```text
┌────────────────────────────────────────────────────────────┐
│ Knowledge                                                   │
├────────────────────────────────────────────────────────────┤
│ [Collections] [Notes] [Context]                              │
│ Scope selector: account / project / conversation             │
├────────────────────────────────────────────────────────────┤
│ Item title       Kind       Scope       Updated               │
├────────────────────────────────────────────────────────────┤
│ Detail / edit                                                   │
│ Provenance · owner · visibility · retention                    │
│ [Edit] [Move scope if supported] [Delete if supported]         │
└────────────────────────────────────────────────────────────┘
```

Memory, notes, knowledge collections and source libraries are not interchangeable. Use the existing backend owner for each. Make scope and visibility legible. Do not implement a second memory or permission store in the browser.

## 9. Compute and Engineering — FE-06

```text
┌────────────────────────────────────────────────────────────┐
│ Workbench                                                   │
├───────────────────────────────┬────────────────────────────┤
│ INPUT / EDITOR                │ RESULT / PREVIEW            │
│ code, parameters, files       │ output, logs, charts        │
│                               │                             │
│ [Validate] [Run]              │ [Download if permitted]     │
├───────────────────────────────┴────────────────────────────┤
│ Execution status · environment · limits · provenance         │
│ Engineering: repository / branch / diff / checks             │
│ [Preview patch] [Apply patch] [Open resulting artifact]       │
└────────────────────────────────────────────────────────────┘
```

Compute and code execution must be authorized, isolated, bounded and observable. Repository changes require explicit scope, diff preview, checks and confirmation. A diff renderer is read-only by default; display must not imply application.

## 10. Studio and outputs — FE-07

```text
┌────────────────────────────────────────────────────────────┐
│ Studio                                                     │
├────────────────────────────────────────────────────────────┤
│ [Documents] [Code] [Data] [Media] [Exports]                  │
├────────────────────────────────────────────────────────────┤
│ Artifact list       Type       Version      Updated          │
├────────────────────────────────────────────────────────────┤
│ ARTIFACT EDITOR / PREVIEW                                   │
│ Content                                                  │
│ Change history · source lineage · owner · status            │
│ [Save] [Compare] [Export] [Share if authorized]             │
└────────────────────────────────────────────────────────────┘
```

Editing generated output needs clear authorship/provenance, save conflict handling, version history and recovery. Export/share actions must use real supported formats and authorization.

## 11. Activity and operations

Activity should answer: what happened, when, to which resource, under whose authority, and with what result? Use real backend events/logs. Distinguish event time from display time and status snapshots from event history. Redact sensitive payloads.

Operations/admin views require role-gated routes and server authorization. Never rely on hidden navigation as access control.

## 12. Search and command palette

Search:
- global entry point;
- resource-type filters;
- permission-filtered results;
- clear result identity and scope;
- keyboard navigation and empty/no-access states;
- no client-side-only authorization.

Command palette:
- a searchable projection of one shared command registry;
- each command declares scope, availability, required permission, confirmation class and keyboard shortcut;
- commands call existing domain operations, never a parallel runtime;
- dangerous commands are not one-keystroke destructive actions.

## 13. Responsive and localization sketches

Mobile chat:

```text
┌──────────────────────────┐
│ ☰  Chat title        ⋯   │
├──────────────────────────┤
│ Message                  │
│ Answer                   │
│ [Sources] [Inspect]      │
│ [rich block]             │
│                          │
├──────────────────────────┤
│ [＋] Message…       [↑]  │
└──────────────────────────┘
```

Localization requirements:
- content-driven sizing rather than fixed text widths;
- Nepali/Devanagari font coverage and tested line-height;
- IME composition must not trigger send prematurely;
- search and selection handle Unicode/mixed scripts;
- use logical CSS properties for layout;
- RTL is a full layout concern when required, not a text-align switch.

## 14. Reusable component checklist

- PageHeader: title, scope, readiness, primary action.
- CapabilityNotice: honest unavailable/degraded/preview/forbidden messaging.
- ResourceList: loading, empty, partial, error, selection, pagination.
- ResourceDetail: stable identity, scope, owner, provenance.
- StatusTimeline: actual lifecycle events and timestamps.
- SourceCitation: source identity/version, accessible label, permission-aware open.
- ActionPreview: effects, target, irreversibility, required permission.
- ConfirmationDialog: explicit confirm/cancel, focus management.
- ActionReceipt: authoritative result and undo availability.
- EmptyState: meaningful first step, no fake records.
- ErrorState: user explanation, safe retry only when valid.
- ResponsiveTable: semantic table, keyboard scroll, mobile fallback.
- BlockFrame: independent error boundary and stable block identity.
- DraftRecoveryNotice: scope, age, conflict and restore/discard choice.

These are design concepts. Reuse existing primitives where present; do not create duplicate components before inventorying the canonical app.
