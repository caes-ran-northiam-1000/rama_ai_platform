# Implementation Decision Trees and Stop Rules

Use these before choosing a library, API, state store, route, renderer or workflow.

## 1. Is the capability ready to build?

```text
User outcome defined?
  no → discovery, do not code
  yes
    Existing implementation/backend owner found?
      no → search source and architecture; record unknown
      yes
        Real contract + auth/scope + lifecycle known?
          no → contract discovery or mark blocked
          yes
            Failure/empty/forbidden behavior known?
              no → define contract questions
              yes
                Smallest vertical slice and evidence measurable?
                  no → narrow the slice
                  yes → candidate for MA prompt
```

## 2. Where should state live?

- Durable domain record/history/version → backend.
- User-controlled preference → local preference store only if product policy permits.
- In-progress unsaved user draft → local draft only with explicit ownership/retention behavior.
- Modal, hover, open panel, selected tab → transient component state.
- Server data cache → established query/cache layer, scoped by identity and cleared on account change.
- Stream accumulator → operation-scoped transient state reconciled with persisted server result.

Never create frontend durable state to compensate for a missing backend entity.

## 3. Should we add a dependency?

Add only if:
1. current code/package does not already solve it;
2. maintenance/security/license/browser compatibility is acceptable;
3. it materially simplifies or improves required behavior;
4. bundle/runtime cost is measured or bounded;
5. tests cover required corpus and fallback;
6. no existing platform/library is adequate.

Otherwise reuse existing dependency or implement a small focused adapter.

## 4. Should we poll, stream or refresh manually?

- Real backend stream with ordering/terminal/auth contract → stream.
- Stable nonterminal status with bounded query contract → poll with backoff and stop conditions.
- Low-frequency/static record → manual refresh or cache policy.
- No lifecycle contract → do not simulate progress.

## 5. Should an action offer undo?

Only if backend defines a reversible operation and can guarantee the inverse/rollback within a stated scope. Otherwise provide a receipt and explain that it cannot be undone.

## 6. Should a preview run in browser?

- Static safe content → render through constrained renderer.
- User/model code or active content → isolated execution environment and permission contract.
- No isolation/runtime → show code/source only; do not execute.
- App-origin iframe with ambient auth → reject.

## 7. Can a capability be called verified?

- Source link exists? That proves only resolution.
- Source passage supports claim? Needs claim-level check.
- Automated grader says yes? Signal, not truth.
- Backend verification contract and evidence exists? Display its defined status.
- Otherwise label as unverified/partial/unknown.

## 8. Is a test fixture safe to delete?

Require a canonicalized path, explicit disposable-root contract, ownership proof, and guards against repository/home/temp/staging/production roots. If any check fails, stop before deletion. A marker file alone is not sufficient proof.

## 9. Can parallel work be delegated?

Only when tasks have independent files/contracts and no overlapping integration surface. One implementation assignment remains active. Parallel discovery or independent corpus drafting may be useful; competing edits, duplicate ownership or separate architectures are not.

## 10. Stop rules

Stop and report when:
- a contract is missing or contradictory;
- authorization semantics are unknown;
- data migration/rollback is undefined;
- destructive cleanup ownership cannot be proven;
- a required credential/runtime is unavailable;
- test failures suggest data loss or cross-account exposure;
- proposed change violates canonical frontend/backend ownership;
- the active prompt's scope would be exceeded.

Do not fill a missing contract with a mock and call it done.
