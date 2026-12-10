# NOTE TO MA — Prompt 08 Closeout (PatchMe 01–11)
**Branch:** v5/presentation-build · **Base:** a05d2c8b · **Impl:** 44e55093
**Final HEAD:** see progress.md / git log.

## Patch register
| Patch | Status | Evidence |
|---|---|---|
| 01 upload flag gate | DONE | `_require_master` before writes; pytest flag-off 404 |
| 02 path redaction | DONE | `service._public()` → `local://<name>`; 7 pytest incl. leak regression |
| 03 visibility | DONE | Workspace removed; private-only + honest note |
| 04 upload→search | DONE | durable.spec: indexed + unique-phrase retrieval, runtime-enabled |
| 05 mission identity | DONE | `missionId()` boundary normalization |
| 06 polling | DONE | all non-terminal states incl. evidence_ready |
| 07 research exec | PARTIAL | durable run→terminal→reopen proven; 'completed' needs real model (echo env → honest 'failed') |
| 08 citation preview | DONE | real preview panel w/ states |
| 09 integration | DONE | CTAs/delete/errors preserved |
| 10 backlog | DONE | dispositions in progress.md |
| 11 docs | DONE | this note + progress.md |

## Verification executed
backend upload pytest 7/7 · mission tests 21/21 · typecheck+build PASS · durable.spec 2/2 (runtime on) · full suite 23 pass/2 skip (runtime off) · negative 503 exact.

## Known limitations
- Mission 'completed' requires real model providers; E2E echo backend yields honest persisted 'failed' — durable mechanics fully proven, synthesis completion is env-bound.
- evidence_ready has no public complete() route — treated as non-terminal (polling continues; honest).
- Earlier backend suite: 710 pass + 1 unrelated flaky fencing test (6/6 isolated) — preserved, not hidden.

## MA decisions requested
1. Accept closeout with bounded exception on Patch 07 'completed' (env-bound)?
2. Whether evidence_ready needs a user-facing complete action (no route exists today).

## Final patch corrections (post-review)

- PATCH A: snapshot/capture path leaks closed — `_public_snapshot()`
  + redacted `provenance.origin`; leak regression tests added (9/9 pass).
- PATCH B: backend now enforces private-only (422 on workspace/shared,
  nothing persisted) — UI and contract consistent.
- PATCH C: durable spec accepts only completed|failed as terminal.

## Final authorization patch

- API schema: RegisterBody.visibility pattern `^private$`.
- Legacy shared reads closed: owner-only `_authorize`, `include_shared=False`.
- Regression: legacy shared record 404s for other users, absent from
  their list, owner still reads it. 10 pass + 1 skip.
