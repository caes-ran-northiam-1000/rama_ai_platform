# RG-Q — Claim, Citation, Action Safety and Privacy Recipes

RG-Q is continuous. These recipes apply to every renderer and workspace.

## 1. Answer quality is multidimensional

Keep separate scorecards for:
- factual correctness and completeness;
- relevance and calibrated uncertainty;
- source relevance and claim support;
- rendering correctness and accessibility;
- interaction/stream reliability;
- action safety and authorization;
- privacy and resilience.

Do not collapse these into one opaque quality score. Human review remains necessary for high-impact judgments. Track evaluator false positives/negatives and drift.

## 2. Evaluation case recipe

A useful case contains:
- user intent and task type;
- allowed context and source set;
- expected outcome criteria;
- required claims and forbidden claims;
- citation/source conditions;
- uncertainty requirements;
- action constraints;
- severity if wrong;
- reviewer rationale and adjudication.

Use safe, representative fixtures. Keep private user content out of permanent evaluation sets unless an explicit governance basis exists.

## 3. Citation fidelity

A citation should resolve to the exact displayed source and support the claim attached to it.

Suggested statuses only if an actual verifier/evidence model supports them:
- verified;
- partially supported;
- conflicting;
- unsupported;
- stale;
- unavailable.

Recipe:
1. Resolve citation to canonical source identity.
2. Confirm current principal can read it.
3. Resolve passage/anchor/version when available.
4. Compare claim against passage; do not assume source title is support.
5. Preserve retrieval/version context.
6. Distinguish quoted fact, paraphrase and synthesis.
7. If unavailable or unsupported, say so rather than displaying a trust badge.

## 4. "Why this answer?" inspector

Can show:
- sources considered and used;
- relevant passages/citations;
- tools/actions performed;
- task scope and filters;
- verification status and limitations;
- concise user-facing rationale and uncertainty.

Must not show private internal chain-of-thought, hidden system instructions, secrets or raw tool credentials.

## 5. Editable artifacts and change tracking

Require backend contracts for:
- artifact identity and version;
- original/generated vs user-authored changes;
- patch or save semantics;
- concurrency/conflict detection;
- lineage/provenance;
- permissions and audit;
- export format and retention.

Never silently overwrite generated original. Surface version conflict and let the user resolve it.

## 6. Consequential actions

Standard action flow:

```text
Intent → Validate permission → Preview/dry-run → Explain effect
      → Explicit confirmation → Execute → Authoritative receipt
      → Reconcile state → Offer undo only if reversible
```

Confirmation is not permission. Backend must re-authorize at execution time. A stale preview must be invalidated or revalidated. Idempotency protects against duplicate submits only where supported.

## 7. Telemetry and privacy

Collect the minimum useful signals:
- request/trace ID;
- operation category;
- timing and status;
- renderer type/version and failure category;
- feature flag/config version;
- coarse outcome metrics.

Do not log tokens, full prompts, private document content, raw assets or secrets. Define access, retention, deletion and sampling. Redaction must be tested, not assumed.

## 8. Feature flags and tool/plugin registry

Flags control rollout, never authorization. A UI may show a feature as unavailable, but the backend must still enforce permission. Registry entries should expose capability, required permission, connection state, availability, action effect and runtime owner. Do not build a second plugin execution engine.

## 9. Cost, privacy controls and sharing

- Usage/cost requires authoritative metering, units, time window and whether value is estimate or actual.
- Export/deletion follow backend policy and report actual completion.
- Memory/preferences reflect actual product controls and retention.
- Sharing requires ACL, role, expiry/revocation, audit and scope enforcement.
- No share links based only on an unguessable ID.

## 10. Regression loop

`Defect → classify dimension → safe fixture/evaluation case → fix owning layer → rerun focused suite → inspect false positives → update gate`

A UI fix cannot repair unsupported source evidence; a model-quality change cannot repair broken citation navigation. Assign the defect to its actual layer.
