# Rama V5 Completion Monolith — Step 4

## Complete Compute, Engineering, Studio, and governed extensions

**Depends on:** Steps 1–3 accepted.  
**Product authority:** [`../../RAMA_V5_COMPLETED_PROPOSAL.md`](../../RAMA_V5_COMPLETED_PROPOSAL.md), §§2.12–2.16, 3, 4.12–4.15, 5, 6–8 and 12.  
**Prior steps:** [`step_1.md`](step_1.md), [`step2.md`](step2.md), [`step3.md`](step3.md).

## Mission

Turn specialized capabilities into complete, safe, explainable product journeys. Backend contracts, thin pages, prototypes, generated previews, and test gateways do not count as finished surfaces until the user can complete the supported operation and inspect its result, evidence, lineage, failure, and recovery path.

## Work packages

### 1. Compute — reproducible analysis

- Complete authorized dataset upload/import, schema/type inspection, profiling, quality/missing-value analysis, supported transformations, statistical operations, visualization, execution history, comparison, and export.
- Preserve dataset identity/version, source lineage, operation/specification, parameters, code/operation version, environment, output manifest, hashes, warnings, errors, timestamps, and resource use.
- Run only closed, reviewed operations in a bounded environment with explicit filesystem/network/resource limits. Enforce owner/project access for inputs and results; identifiers and dataset URNs are not permissions.
- Make charts accessible and honest about units, scales, missingness, assumptions, sampling, and uncertainty. Provide helpful states for invalid input, unsupported operation, timeout, partial output, and rerun.
- Prove the browser journey: choose dataset → inspect/profile → configure operation → run → inspect result/provenance/warnings → visualize → export/reopen.

### 2. Engineering — safe repository work

- Complete authorized repo registration and branch context, symlink-safe structure/search/intelligence, project linkage, and evidence-linked explanations.
- Complete isolated worktree lifecycle, patch proposal/diff, file review, submit/withdraw, approval, bounded test execution, result manifest, apply/promote decision, conflict handling, rollback/reconciliation, and cleanup.
- Bind every execution record to immutable repository identity, commit/base hash, exact allowlisted argv, environment, exit status, logs, and generated evidence. No shell expansion, arbitrary command, unreviewed Git mutation, or deployment side effect.
- Keep patch proposal, approved patch, applied change, merged change, and deployed release as separate truthful states. The UI must show the exact diff and effects before approval.
- Prove the browser journey: register/select repo → inspect → propose/review diff → approve bounded action → run tests on exact revision → inspect evidence/failure → apply or reject → verify resulting state/cleanup.

### 3. Studio and artifact lifecycle

- Reconcile documents, reports, charts, datasets, code outputs, presentations, spreadsheets, images, and supported media under the Step 1 artifact/resource contract.
- Provide create-from-prompt/conversation/project/source/research, direct edit, selected-content revision, compare/accept/reject, version/history, source/data lineage, save-state, reopen, and supported export.
- Distinguish inline preview, editable artifact, and successful exported file. Verify format fidelity; do not advertise a format whose essential content silently disappears.
- Remove localStorage-only or fabricated relationship/progress states where the UI presents them as durable truth. Persist authoritative artifact state and make restore/delete/export controls clear.

### 4. Multimodal, integrations, and personalization decisions

- Resolve each proposal-level gate through explicit product/architecture, provider, privacy, safety, consent, retention, evaluation, and operational decisions before implementation or enablement: browser automation, OCR/vision, audio input/transcription, TTS/voice, media generation, recurring schedules, connectors, and personalization.
- For every approved capability, define supported formats/limits, provider/data path, user consent, scope/authorization, provenance, cancellation, deletion, costs, failure states, and abuse/injection boundaries. Implement a vertical UI-to-provider-to-artifact path behind revocable capability/feature controls.
- Implement typed integrations with scoped credentials, least privilege, provenance, consistent errors, revocation, and no secret exposure. Keep provider-specific behavior behind the gateway.
- Personalization must separate explicit preferences from inference, expose inspection/correction/disable/delete controls, stay within user/project scope, and be evaluated for utility and unwanted bias.
- Recurring schedules require approved durable identity, missed-run, idempotency, pause/resume, ownership, concurrency, and observability semantics. Do not substitute AgentScheduler for recurrence.
- A capability whose contract or consent decision is not approved remains explicitly gated and is not counted as completed. The final graduation step must report any such gate as an unresolved blocker to full-proposal completion, not as a shipped feature. Resolve the contract and implement the approved capability before claiming the entire proposal is actualized.

## Step 4 completion gate

- Compute and Engineering each have complete user-visible paths, not just APIs or a page shell; their full journeys and negative authorization/safety paths pass on an exact SHA.
- Artifacts survive refresh/restart, retain owner/project scope and lineage, and can be edited/exported/reopened without false success states.
- Every approved modality/integration/personalization capability has a reviewed contract, consent and revocation flow, evaluation evidence, provider boundary, cost/error states, and end-to-end proof. Every unapproved one is visibly gated and documented as not delivered.
- Exact-revision execution, reproducibility manifests, project scoping, export fidelity, accessibility of charts/artifacts, sandbox escape attempts, and secrets/credential redaction are verified.
- Update Compute, Engineering, Studio, Multimodal, Integrations, Personalization, and Security/Privacy capability rows with explicit accepted/implemented/gated status and evidence links.

## Required handoff

Deliver Compute reproducibility bundles, Engineering diff/test evidence, artifact/export fidelity evidence, provider/modality decision records, consent and revocation journeys, updated matrix rows, known limitations, and exact SHA. Step 5 must not declare a gated capability shipped merely because this step records its proposal.

## Coverage contract (added 2026-11-29)

This step owns: Proposal §§2.12–2.16 (Compute/Engineering/Studio/Multimodal/Learning), 3, 4.12–4.15 (tool/compute/engineering/artifact services), 5, 6–8.

§12 domains owned here: Compute, Engineering, Studio, Multimodal, Personalization, Integrations (connector implementations + revocation).

ADRs consumed: ADR-02 (browser engine — gated spike), ADR-03 (provider gateway for modality providers), ADR-09 (TTS/audio consent+eval), ADR-10 (schedules if approved). Every gated capability needs explicit owner decision + contract + consent/revocation + eval evidence before enablement.
