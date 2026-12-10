# RG-Q — Continuous Quality, Trust and Governance Guide

**Status:** continuous track across RG-I, RG-R and FE. This guide is preparation, not an independent implementation assignment.

## 1. Quality dimensions must remain separate

Evaluate these independently:
1. Answer correctness and usefulness.
2. Evidence/citation support.
3. Protocol and renderer correctness.
4. UI reliability/accessibility.
5. Backend authorization/privacy.
6. Action safety and truthful execution state.
7. Performance and resilience.

A visually correct answer can be factually wrong. A cited answer can cite an irrelevant source. A correct API response can still be unauthorized for a different principal. Do not collapse these into one “quality score”.

## 2. Existing trust-related backend surfaces

- `routers/v5_citations.py`: citation resolution route.
- `routers/v5_evidence.py`: claim ledger, claim status/events/summary, evidence links.
- `routers/v5_trust.py`: read-only governance aggregation over existing stores; no new DB.
- `routers/v5_observability.py`: read-only projections over agent/runtime stores.
- `routers/v5_activity.py`: unified activity/trace read surface.
- `routers/v5_flags.py`: feature-flag and capability-adjacent surfaces.
- `routers/v5_capabilities.py`: capability registry.

These are starting points. Inspect service ownership, principal checks, response models and flags before wiring UI. A route being present does not mean the corresponding feature flag is enabled in a target environment.

## 3. Workstreams

### Answer-quality evaluation
Maintain task sets for factual correctness, relevance, completeness, calibrated uncertainty and action outcomes. Version datasets and expected criteria. Keep evaluation separate from renderer snapshots.

### Citation fidelity
Resolve every citation to the actual source. Verify source identity/version and that the source supports the linked claim. Distinguish direct evidence from synthesis and unsupported statements. Never infer support from citation presence alone.

### Why-this-answer inspector
Show user-facing sources, evidence, relevant actions/tools, scope and concise explanation of the work. This is not a private chain-of-thought viewer.

### Editable artifacts and change tracking
Preserve user-authored vs AI-generated changes, versions and provenance. Do not claim durable edits until backend persistence/version APIs exist.

### Consequential-action safety
Preview/dry-run before supported consequential actions; explicit confirmation; clear action receipt; undo/rollback only when truly implemented and reversible. Do not promise undo where no rollback contract exists.

### Observability and privacy
Instrument latency, stream state, renderer failures, job outcomes and authorization denials with minimal metadata. Redact credentials, personal content and secrets. Define retention and access boundaries before shipping telemetry.

### Feature flags and rollout
Use existing flag registry. Flags govern availability, never replace backend authorization. Support safe rollout and rollback without bypassing auth.

### Tool/plugin registry
Surface existing capability, permission, connection and availability state. Do not build a parallel plugin runtime or assume a UI toggle connects/disconnects a real provider.

### Privacy and user control
Data export/deletion, memory/preferences and retention require explicit product/backend policy and verified server behavior. Do not treat localStorage clearing as account data deletion.

### Cost transparency and resilience
Show usage/cost only when backend data and units are reliable. Build low-bandwidth and offline states without caching private API data insecurely.

## 4. RG-Q release gates

- Representative answer/evidence evaluations pass their declared thresholds.
- Citation resolution and claim-to-source checks pass.
- User-facing explanation shows evidence/actions without private chain-of-thought.
- Sensitive content/secrets are not leaked into telemetry.
- Feature flags cannot bypass authorization.
- Consequential actions have preview/confirmation/receipt; undo only where real.
- Accessibility and performance evidence is measured on declared devices.
- Export/deletion and memory controls match backend policy.
- No unsupported cost estimates or fabricated agent/plugin status.

RG-Q is not a final cosmetic sweep. Apply the relevant gates to every FE/RG-R slice.
