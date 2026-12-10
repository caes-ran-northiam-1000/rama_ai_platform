# 06 — Research, Retrieval and Evidence

## 1. Retrieval path
~~~text
question + explicit scope → backend authorization → permitted retrieval
 → rank/deduplicate → preserve source/version/provenance
 → bounded evidence context → candidate claims
 → verify source references/support → citations and caveats
~~~

## 2. Existing Rama rule: scoped retrieval
The current researcher maps authorized ResourceRef values to calls through worker-bound ScopedToolGateway. SOURCE uses source.get; CONVERSATION/PROJECT use context.retrieve with resource-specific IDs. Unsupported types are skipped honestly.

A tool without a resource-scope parameter must not substitute for scoped retrieval. A global knowledge search cannot stand in for one-resource retrieval if it cannot enforce scope. Resource IDs are not auth tokens; the owning service authorizes the principal.

## 3. Evidence dimensions
| Dimension | Meaning |
|---|---|
| Source identity/version | stable ID and version/hash if provided |
| Retrieval scope/method | why eligible and how found |
| Evidence level | full text, excerpt, metadata, unavailable |
| Passage | exact text used |
| Claim | proposition made |
| Support | supported, contradicted, partial, unverified |
| Freshness/conflict | trustworthy timestamp/version and conflicts |
| Caveat | missing, stale, conflicting or weak evidence |

Citation presence does not prove claim support.

## 4. Claim evidence target
~~~ts
type ClaimEvidence = {
  claimId: string;
  text: string;
  sourceRefs: Array<{
    sourceId: string;
    sourceVersion?: string;
    passageId?: string;
    evidenceLevel: "full_text" | "excerpt" | "metadata";
  }>;
  support: "supported" | "partial" | "contradicted" | "unverified";
  caveats: string[];
};
~~~
Design target only until backend owner, persistence and API are confirmed.

## 5. Citation verification
Resolution: does citation resolve to authorized source? Identity: same source/version? Passage: quote exists? Relevance: related to claim? Support: evidence entails, contradicts or partially supports? Freshness/conflict: newer or conflicting sources?

Exact quote match proves passage existence, not entailment. Similarity is a signal, not proof. Model confidence is not calibrated probability.

## 6. Ranking and context
Lexical/vector retrieval, rank fusion, reranking and diversity may help where corpus/current architecture justify them. Authorize scope before ranking; preserve IDs through chunking; bound candidates/tokens/time; separate relevance from support; never widen scope on empty results.

Label retrieved text as untrusted data. Preserve boundaries/IDs. Truncation is explicit. Use actual tokenizer where available; character estimates are heuristics.

## 7. Research UI and evaluation
Show answer/report, source/evidence level, claim citations, conflicts, missing evidence, scope/method, freshness and limitations. Do not expose hidden chain-of-thought; show source trace, actions, concise rationale and uncertainty.

Include answerable, unanswerable, conflicting, stale, low-quality snippet, metadata-only, scope-denied, fabricated-citation and injection cases. Measure resolution, support, abstention, relevance and completeness separately.

## 8. Stop conditions
If full text is unavailable, do not present metadata as content. If authorization cannot be proven, exclude the source. If evidence is insufficient, abstain or label partial.
