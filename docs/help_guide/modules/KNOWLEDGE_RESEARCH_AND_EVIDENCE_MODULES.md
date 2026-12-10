# Knowledge Modules — Sources, Retrieval, Research, Claims and Memory

## 1. Sources and intake
Outcome: capture/upload source, follow processing and use only in authorized scope.

Anchors: v5 intake router/service, asset store, snapshot parsing and source.get.

Separate upload accepted, bytes persisted, captured, text extracted, indexed/searchable and usable as evidence. Metadata-only is not full-text evidence. Preserve version/hash only when service supplies it.

Acceptance: size/type limits, owner scope, duplicate, capture-required, unsupported, parser failure, partial extraction, indexing, missing asset, cross-principal denial.

## 2. Library and knowledge
Confirm collection owner, sharing ACL, document scope, list/detail/preview/delete, indexing lifecycle, versioning, pagination and retention. A frontend list is not an ACL. Do not invent sharing where no backend contract exists.

## 3. Retrieval
Current researcher maps explicit ResourceRef values to scoped calls through worker gateway. Preserve that pattern. Never widen a scoped request to global retrieval because a tool lacks scope.

Acceptance: each resource type, unsupported type skip, empty scope means no retrieval, wrong resource excluded, principal denial, bounded calls/context.

## 4. Research
Outcome: ask question, inspect run, review evidence and produce answer/report.

Responsibilities: explicit scope; retrieval method/evidence level; stable source identity/version; bounded context; answer/caveats; claim/citation mapping; honest abstention. Research run is not a mission, chat response or artifact.

## 5. Claim/citation
Candidate contract: claim ID/text, source refs, source version/passage, evidence level, support state, caveats/conflicts. Design proposal until backend owner/API confirmed.

Verification: citation resolves; identity matches; passage exists; passage relevant; evidence supports claim; freshness/conflict assessed. Quote match proves passage existence, not entailment. Model confidence is not calibrated probability.

## 6. Memory
Identify actual memory owner, consent, retention, deletion, export, account scope and settings before implementation. Do not create a second memory DB or silently save conversation content.

Acceptance: explicit policy, user visibility, edit/delete, scope isolation, sensitive-data policy, stale-memory handling and deletion proof.

## 7. Knowledge graph
Candidate: source-linked entities/relations, conflict tracking and graph visualization. Every edge needs provenance and lifecycle. Random/example edges are never real knowledge. Confirm graph owner/query contract first.
