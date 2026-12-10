# RG-Q — Evaluation, Trust and Governance

## Separate quality dimensions
Evaluate answer correctness/completeness/relevance/uncertainty; evidence relevance and claim support; rendering conformance/accessibility; interaction/stream/action reliability; security/privacy/authorization. A beautiful answer can be wrong; a correct answer can be rendered badly.

## Answer evaluation
Build representative task sets with intent, allowed context, expected criteria, required/forbidden claims, source conditions, uncertainty and action safety. Human review remains necessary for high-impact judgments. Automated graders are signals, not ground truth; track false positives/negatives and evaluator drift.

## Citation fidelity
A citation must resolve to displayed source and support its associated claim. Distinguish verified, partial/weak, unsupported, conflicting, stale and unavailable. Never display a verified badge unless a real backend/evaluation process supplies that status. Preserve source identity/version/passage where available.

## Why-this-answer
Show sources considered/used, actions/tools, scope, verification and concise rationale. Never expose private internal chain-of-thought. Label inference and uncertainty.

## Consequential actions
Use preview/dry-run, effect summary, explicit confirmation and backend audit. Offer undo only for genuinely reversible operations with backend rollback contract. Confirmation does not replace authorization.

## Governance
Retention/export/deletion follow backend policy. Memory controls reflect actual product behavior. Telemetry is minimized/redacted/access-controlled. Feature flags never bypass auth. Sharing requires scope, expiry/revocation and ACL. Usage/cost requires authoritative data, units and time window.

## Continuous loop
Capture defect safely -> create evaluation/corpus case -> classify owning dimension -> fix owning layer -> rerun regression -> inspect false positives -> update metric and release gate.
