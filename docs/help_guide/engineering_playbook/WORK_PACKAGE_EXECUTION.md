# Work-Package Execution Playbook

## Authority
The active Master Build Prompt defines scope and acceptance. This guide standardizes execution but cannot expand scope. Devin is the sole implementer; MA reviews and accepts; one coherent assignment is active at a time.

## Lifecycle
```text
Prompt + current state -> refresh SHA/source/contracts -> bound vertical slice
 -> implement incrementally -> focused tests/build/real-backend journey
 -> record exact evidence -> push -> stop for MA review
```

### Baseline
- Confirm repo, branch, clean/dirty state and starting SHA.
- Read current state, active prompt, relevant Grace Plan sections and mission guide.
- Refresh source paths/blob SHAs, package scripts, OpenAPI and flags.
- Inspect the latest progress ledger entry.

### Bound the slice
Define user outcome, in-scope areas, exclusions, dependencies, risks, tests, evidence and stop condition. If a backend/authorization contract is missing, report it; do not invent a mock contract.

### Implement
- Keep the canonical app buildable.
- Reuse existing abstractions and runtimes.
- Avoid broad rewrites, duplicate state owners and second execution systems.
- Preserve compatibility until replacement journeys pass.
- Every visible control must work or be explicitly unavailable.
- Add regression coverage with the fix.

### Verify proportionately
Run checks affected by the change; broaden for shared boundaries, security/auth, protocol changes or release gates. Inspect actual scripts; never invent lint/unit/e2e commands. Browser claims require real FastAPI serving built canonical `frontend/dist`.

### Evidence
Record assignment ID, start/final SHAs, changed files, exact commands/results, test counts, browser/config/viewport, traces/screenshots, limitations, skipped checks, blockers and ADR/corpus changes.

### Handoff
Push implementation and ledger, report implemented/tested/browser-verified separately, and stop. Do not self-accept or start the next mission.

## Status vocabulary
Proposed; Implemented; Tested; Browser-verified; Accepted (MA only); Blocked; Deferred. A green build is not acceptance. Mocked browser evidence is not real-backend verification.

## Stop/escalate
Stop affected scope for missing authorization, new durable entities/API, destructive test-data risk, material unreviewed dependency, prompt/source conflict or test weakening.

## Definition of done
- [ ] Scope matches prompt.
- [ ] Current source/contracts inspected.
- [ ] No forbidden frontend/archive/runtime changed.
- [ ] Relevant checks pass or are honestly reported.
- [ ] Real-backend journey passes where required.
- [ ] Regression cases added.
- [ ] No fake data/success/progress.
- [ ] Ledger updated with exact evidence.
- [ ] Commit pushed; MA review requested; stop.
