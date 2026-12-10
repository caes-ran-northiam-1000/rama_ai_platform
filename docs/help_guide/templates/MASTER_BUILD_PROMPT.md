# Master Build Prompt Template

> MA fills this template after reviewing the prior delivery. This template is not itself an assignment.

## Mission identity
- Mission ID/title:
- Implementation owner: Devin
- Repository/branch:
- Starting full SHA:
- Progress ledger:
- Master Help Guide files to read (exact paths, in order):

## Current verified state
- What exists:
- What is accepted:
- What is reported but not yet verified:
- Known defects:
- External dependencies/blockers:
- Evidence/source SHAs:

## User outcome and objective
State the single coherent user-visible or platform outcome. Define what success changes for users and what remains unchanged.

## Required implementation
List concrete outcomes and the sequence to reach them. Separate required behavior from recommended approach. Name exact source paths/contracts only after current inspection.

## Architecture invariants
- Canonical frontend only: `rama-platform/frontend`.
- Frozen V4 archive: `_old_web_app_v4`; do not modify.
- No duplicate backend runtime, scheduler, queue, worker, store, asset pipeline or renderer.
- Backend authorization and durable state remain authoritative.
- Right contextual panel remains disabled unless explicitly authorized by a later accepted contract.
- Preserve compatibility and existing accepted behavior.

## Scope boundaries
Explicit in-scope, out-of-scope, deferred and blocked items. No future roadmap item becomes authorized merely because its help guide exists.

## Execution sequence
1. Refresh branch and read current ledger/source.
2. Verify contracts/dependencies.
3. Implement the smallest coherent path.
4. Add focused tests.
5. Run real-path browser/integration acceptance where relevant.
6. Record evidence and stop.

## Acceptance gates
For each gate specify exact observable behavior, command/test name, artifact and pass condition. Distinguish unit, service, API, browser, production-path and product acceptance.

## Verification
- Frontend typecheck/build:
- Backend focused tests:
- Playwright/browser:
- Security/authz:
- Accessibility:
- Performance:
- Production static-serving:
- Any justified broader suite:

## Evidence and reporting
Record exact SHAs, files, commands, exit codes, counts, traces/screenshots/log paths, environment summary, blockers and limitations in `progress.md`. Do not expose secrets.

## Definition of done and stop condition
State what must pass, what may remain explicitly blocked, who decides acceptance, and where Devin must stop for MA review.
