# Master Help Guide Template

> Build after inspecting the current repository and the exact assignment. This guide supports the prompt; it never expands its scope.

## Mission and authority
- Mission ID/title:
- Current prompt:
- Branch and inspected full SHA:
- Prompt scope/stop condition:
- Guide last verified date:

## Verified current architecture
List exact source paths, relevant functions/types, contracts and blob SHAs. Distinguish source facts from progress-report claims.

## Data and control flow
Show the actual request/event/data path from UI to backend and back. Mark trust boundaries, authorization, persistence and failure points.

## Source map
| Path | Responsibility | What to inspect/change | Contract or caveat |
|---|---|---|---|

## Implementation recipes
Provide source-grounded patterns, code excerpts or command examples. Never invent function signatures, API routes, schema fields or dependencies. Mark illustrative pseudocode explicitly.

## Step-by-step execution
Order the implementation to minimize rework and preserve a buildable state. Identify parallel work only when it cannot cause competing edits.

## Tests and acceptance
List exact focused commands and observable outcomes. Distinguish unit, integration, API, browser and production-path evidence. Include negative/security cases where relevant.

## Debugging playbook
For each likely failure, identify the boundary to inspect, evidence to capture and safe local correction. Hypotheses must remain labeled as hypotheses until proven.

## Dependencies and blockers
Name exact missing contracts, credentials, permissions or services. Never simulate success or weaken authorization to bypass them.

## Known pitfalls and trade-offs
Record prior failures, compatibility risks, migrations, performance implications and what must not be changed.

## Completion handoff
List exact evidence Devin must place in `progress.md`, what MA will review, and the required stop point.

## Freshness
Record inspected commit SHA and source blob SHAs. Refresh after any implementation changes that alter these contracts.
