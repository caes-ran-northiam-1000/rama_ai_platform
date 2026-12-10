# Observability, Durable Jobs and Recovery Playbook

## 1. Domain state is the user-facing truth

A job runtime executes work; a domain object explains what the work means. Show source indexing through the source/document domain, research progress through the mission domain, and compute progress through the compute run domain. Do not make a generic jobs table the primary product model.

## 2. Existing execution infrastructure

Rama already has Sydney durable jobs and V5 mission/job bridges. Reuse the runtime, idempotency mechanisms, handler registry, worker lifecycle and event/audit conventions. New work should add a job kind only when the domain needs a new operation and the canonical runtime supports it.

## 3. Status projections

A safe status response usually contains:
- domain object ID;
- lifecycle state;
- current step or bounded progress if real;
- created/started/updated/completed timestamps;
- safe error code/message;
- retryable flag if the service knows it;
- result reference or job link if authorized.

Do not expose raw job payload, local path, environment secrets, arbitrary logs or another tenant's execution.

## 4. Idempotency and retries

- Choose a stable idempotency key from the domain operation identity.
- Make repeated requests return the same operation or a clear conflict.
- Distinguish retrying a failed operation from creating a new version/run.
- Use at-least-once execution assumptions for external effects.
- Persist checkpoints and reconcile after worker restart.
- Never claim exactly-once external side effects without a provider-level guarantee.

## 5. UI refresh and event behavior

- Refresh detail after a mutation.
- Poll only while work is non-terminal and the page is visible.
- Use bounded intervals/backoff and stop on unmount, hidden page, terminal state or auth loss.
- Keep a manual refresh control.
- Prefer an existing authorized event feed if it already carries the needed state.
- Do not invent percentage progress when only queued/running is known.

## 6. Failure recovery

Classify failure:
- validation/permanent: user must change input;
- authorization: stop and do not retry automatically;
- transient provider/network: safe retry may be offered;
- conflict/stale: reload current state before retry;
- partial completion: show completed steps and unresolved steps;
- worker interruption: recover from persisted job/mission state;
- missing linkage: expose recoverable error and alert operations rather than guessing.

## 7. Operational evidence

For meaningful job-backed changes, operate a real job and show:
- it was accepted;
- it ran through the existing runtime;
- status changed in durable state;
- refresh/reopen recovers the same state;
- terminal result/error is represented accurately;
- duplicate/retry behavior is safe.

Do not call a feature complete solely because a queue returned a job ID.
