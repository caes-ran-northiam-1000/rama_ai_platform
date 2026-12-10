# End-to-End User Journeys and Acceptance Blueprints

These journey maps turn Render / Trust / Act into testable product outcomes. They are future acceptance design, not a claim that all backend capabilities already exist. Each journey must be activated only where its actual contracts and permissions are ready.

## 1. Journey A — Ask, cite, inspect and export

```mermaid
flowchart TD
  A[User asks a question] --> B[Composer validates input and scope]
  B --> C[Backend processes request]
  C --> D[Stream answer and rich blocks]
  D --> E[Resolve displayed citations]
  E --> F[Inspect evidence and limitations]
  F --> G[Export supported output]
  G --> H[Authoritative export receipt]
```

Acceptance:
- prompt and attachments are preserved on recoverable errors;
- stream lifecycle is truthful and stable;
- each citation resolves to the displayed source identity/version where available;
- claim support is not inferred from citation presence;
- inspector exposes sources, actions, scope and limitations without hidden chain-of-thought;
- export uses a supported format and permission check.

Negative cases:
- source deleted or inaccessible;
- citation marker malformed;
- answer interrupted;
- export unsupported;
- authorization changes between render and export.

## 2. Journey B — Upload, process, index and research

```mermaid
flowchart TD
  A[Choose source] --> B[Validate file/type/size]
  B --> C[Upload to existing intake owner]
  C --> D[Backend receipt]
  D --> E[Processing lifecycle]
  E --> F{Indexed?}
  F -->|Yes| G[Source appears in authorized library]
  F -->|Partial or failed| H[Show truthful processing state]
  G --> I[Use source in research]
```

Acceptance:
- accepted bytes are distinct from completed processing and indexing;
- ownership/scope is visible;
- byte integrity is asserted only where a trusted expected value exists;
- missing/forbidden assets do not collapse surrounding content;
- retries are safe and idempotency-aware;
- source is searchable only when the backend says it is indexed and authorized.

## 3. Journey C — Research to finished report

```mermaid
flowchart TD
  A[Research question] --> B[Start real research run]
  B --> C[Observe actual run lifecycle]
  C --> D[Inspect sources and claims]
  D --> E[Review conflicts and evidence gaps]
  E --> F[Generate report artifact]
  F --> G[Edit and save version]
  G --> H[Compare / export]
```

Acceptance:
- research run identity and status come from backend;
- sources and claims have stable identity;
- unverified claims remain marked;
- report artifact has provenance;
- user edits survive recoverable save failures;
- version conflicts are surfaced, not silently overwritten.

## 4. Journey D — Mission delegation and result

```mermaid
flowchart TD
  A[Define objective] --> B[Validate scope and permission]
  B --> C[Preview delegation]
  C --> D[Confirm]
  D --> E[Existing mission/execution system]
  E --> F[Observe queued/running/blocked states]
  F --> G[Inspect result and evidence]
  G --> H[Open resulting artifact]
```

Acceptance:
- existing mission progression remains the execution owner;
- agent capability and availability are not conflated;
- cancellation is a request until confirmed;
- user can inspect actual steps and evidence;
- no duplicate scheduler/queue/runtime is introduced.

## 5. Journey E — Engineering patch safely

```mermaid
flowchart TD
  A[Choose repository and branch] --> B[Inspect authorization/scope]
  B --> C[Prepare proposed change]
  C --> D[Show diff and affected files]
  D --> E[Run supported checks]
  E --> F[Preview effects]
  F --> G{Explicit confirmation?}
  G -->|No| H[Cancel with no mutation]
  G -->|Yes| I[Existing backend executes patch]
  I --> J[Authoritative receipt and resulting revision]
```

Acceptance:
- diff is read-only until an explicit action;
- target repository/branch and affected files are visible;
- checks are reported with exact outcomes;
- apply action uses backend authorization;
- receipt reports resulting commit/revision;
- undo is shown only when supported by the backend.

## 6. Journey F — Account switch and privacy

```mermaid
flowchart TD
  A[Account A session] --> B[Private data visible]
  B --> C[Logout or account switch]
  C --> D[Clear A-scoped in-memory state]
  D --> E[Resolve Account B session]
  E --> F[Load B-scoped data only]
  F --> G[Verify no A data or private cache leakage]
```

Acceptance:
- old account requests cannot commit after switch;
- private data is not shown during auth bootstrap;
- memory/cache/draft policy is explicit;
- service worker does not cache private authenticated responses;
- cross-principal negative proof remains green.

## 7. Journey G — Mobile rich-content conversation

Acceptance:
- deep link opens correct authorized conversation;
- rich blocks fit narrow viewport without page-level horizontal overflow;
- wide code/table/diff regions remain independently keyboard-scrollable;
- composer stays reachable above virtual keyboard;
- screen reader announces lifecycle milestones;
- IME composition does not send prematurely;
- reduced motion and touch interaction are respected.

## 8. Cross-journey state coverage

For each route and operation, record whether these states apply and how they are tested:

| State | Required UX behavior |
|---|---|
| Loading | progress is visible without layout chaos |
| Empty | clear next step; never fake records |
| Partial | identify what is missing and preserve available data |
| Read-only | explain why mutation is unavailable |
| Preview | label as preview and avoid persistence claims |
| Degraded | preserve unaffected capabilities |
| Unavailable | explain known dependency and safe retry policy |
| Forbidden | no protected details or action |
| Error | actionable, preserves user work |
| Success | authoritative result, not optimistic assumption |
| Interrupted | clearly not complete |
| Conflict | preserve draft and show resolution path |

## 9. Test evidence packet

Every journey packet should contain:
- exact branch and start/final SHA;
- frontend build hash and backend revision;
- environment and feature flags;
- principal/account/resource scope;
- test command and exact exit status;
- test names and assertions;
- browser/device/network profile;
- screenshots/traces/log artifact paths;
- cleanup verification;
- known limitations and blocked dependencies;
- distinction between reported, independently verified and accepted.

## 10. Release journey gate

Release readiness requires all mandatory journeys for the release scope, not every hypothetical feature in the roadmap. For each journey:
- the user outcome is defined;
- real contracts are confirmed;
- authorization and isolation are tested;
- failure states are honest;
- rendering/accessibility checks pass;
- performance method and results are recorded;
- no critical unresolved defect remains;
- blocked out-of-scope capabilities are listed plainly.

A passing build is necessary, never sufficient, for product acceptance.
