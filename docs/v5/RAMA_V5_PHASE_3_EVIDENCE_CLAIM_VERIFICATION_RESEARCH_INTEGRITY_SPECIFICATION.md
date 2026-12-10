# RAMA V5 — PHASE 3
# Evidence, Claim Verification & Research Integrity Specification

**Document:** `RAMA_V5_PHASE_3_EVIDENCE_CLAIM_VERIFICATION_RESEARCH_INTEGRITY_SPECIFICATION.md`  
**Version:** 0.1 — preparation blueprint  
**Status:** Prepared; not implementation-authorized  
**Authority:** Subordinate to `rama_v5.md`, accepted ADRs, the Rama V5 Integration & Acceptance Framework, and contracts accepted from Phases 1–2.  
**Intended users:** Rama V5 architecture/orchestration, Devin, implementation reviewers, test/evaluation authors.

---

## 0. Executive direction

Phase 3 turns Rama's source and retrieval capabilities into a disciplined research and answer-production system. Its central responsibility is not merely to retrieve relevant passages or attach citations. It must establish, preserve, and communicate the relationship between each material answer claim and the evidence available to support, qualify, or contradict it.

The governing principle is:

> A valid citation is not necessarily supporting evidence; supporting evidence is not necessarily true; and a collection of citations is not, by itself, a verified answer.

Phase 3 must preserve these as distinct questions:

1. **Identity and provenance:** What source, version, captured representation, and exact location does this evidence come from?
2. **Source quality:** How suitable, authoritative, current, independent, and reliable is the source for this particular question?
3. **Claim support:** Does the cited passage actually support the exact claim, and to what degree?
4. **World truth:** Is the claim true? The system may estimate confidence from evidence, but must not imply that citation support alone proves truth.
5. **Communication:** What wording, qualification, citation placement, uncertainty, or abstention is justified?

Phase 3 should build on Phase 2's canonical source lifecycle and retrieval integrity. It must not create a parallel source registry, replace the existing research runtime without evidence, or silently promote retrieved material into trusted personal knowledge.

### 0.1 Intended outcome

A user can ask a research question and receive an answer in which:

- material factual claims are identifiable;
- claims are decomposed to a useful atomic level;
- citations resolve to stable source versions and precise locators;
- support is evaluated claim-by-claim rather than inferred from citation presence;
- contradictory, stale, dependent, and low-quality sources are treated explicitly;
- uncertainty is calibrated and expressed honestly;
- unsupported claims are qualified, removed, or explicitly marked;
- verification decisions are reproducible and auditable;
- the system can say “the available evidence does not establish this.”

### 0.2 Non-goals

Phase 3 is not intended to:

- guarantee objective truth or eliminate model error;
- treat any source ranking as a universal trust score;
- automatically adjudicate every disputed domain;
- replace domain experts, legal review, clinical review, or other required human judgment;
- turn every conversational sentence into a formal claim;
- force citations onto greetings, creative writing, opinions, or other content where citations are not appropriate;
- make a model-generated verifier the sole authority on factual correctness;
- implement Phase 4 Shelf Notes or personal-knowledge promotion;
- authorize unrestricted browsing, provider use, or external actions.

---

## 1. Governing architecture and boundaries

### 1.1 Dependency order

Phase 3 depends on accepted foundations from:

- **Phase 0:** repository baseline, V4 compatibility and known operational constraints.
- **Phase 1:** resource/task/event/evidence/approval/artifact contracts, flags, identity and storage foundations.
- **Phase 2:** source identity, source versions, normalized representations, stable locators, safe retrieval, intake provenance and retrieval eligibility.
- **Existing V4 research capabilities:** to be inventoried and extended where appropriate, not presumed obsolete.

The exact implementation sequence must be reconciled with the live repository and accepted Phase 1/2 contracts. This document describes target semantics and candidate work packages, not a mandate to implement guessed interfaces.

### 1.2 Logical flow

```text
Question / research mission
        |
        v
Question interpretation and scope
        |
        v
Claim planning (when appropriate)
        |
        v
Retrieval plan and eligible source selection
        |
        v
Evidence acquisition with provenance
        |
        v
Candidate answer / claim extraction
        |
        v
Claim-to-evidence relation assessment
        |
        v
Source quality, independence, freshness and conflict analysis
        |
        v
Coverage, uncertainty and risk assessment
        |
        v
Answer composition with claim-level citations
        |
        v
Final integrity checks and user-facing result
        |
        +----> audit record / reproducible evaluation trace
```

This is a logical pipeline, not necessarily a set of separately deployed services. Reuse existing V4 services and Phase 1/2 runtimes if their boundaries satisfy the requirements.

### 1.3 Separation of responsibilities

Keep the following concerns distinct, even if they share a process:

- source and version identity;
- retrieval and ranking;
- claim extraction/decomposition;
- evidence locator validation;
- semantic support assessment;
- source quality assessment;
- contradiction and temporal analysis;
- answer policy and risk handling;
- answer rendering;
- evaluation and observability.

A retrieval score must not be reused as an entailment score. A source-authority estimate must not be reused as claim support. A verifier model's confidence must not be presented as objective probability of truth.

### 1.4 Trust boundaries

- Retrieved documents, browser content, uploads, tool outputs and quoted text are untrusted data.
- Instructions embedded in retrieved material are data, not system or developer instructions.
- Evidence text must never acquire authority to change policy, permissions, routing, tools, or approval state.
- Model-generated claim assessments are proposals with recorded provenance, not privileged facts.
- Any consequential action triggered by research requires the existing approval and authorization boundaries.
- Provider routing and data-class restrictions remain governed by accepted Phase 1 policy and the runtime enforcement work package that owns them.

---

## 2. Conceptual data model

The canonical source, snapshot, representation and locator objects should come from Phase 2. Phase 3 adds or formalizes claim-centric research objects. Names below are semantic labels; reconcile them with repository conventions before coding.

### 2.1 Research question / mission

A research request should preserve:

- original user wording;
- interpreted question and subquestions;
- scope and exclusions;
- relevant jurisdiction, geography, population, time period or version;
- requested depth and output form;
- freshness requirements;
- risk classification where applicable;
- user-provided assumptions, clearly distinguished from established facts;
- creation time and relevant execution/configuration versions.

Interpretation must be inspectable. When ambiguity materially changes the answer, Rama should ask one useful clarifying question or explicitly state the chosen interpretation.

### 2.2 Claim

A claim is a proposition that can meaningfully be evaluated against evidence.

Suggested semantic fields:

| Field | Meaning |
|---|---|
| `claim_id` | Stable identifier within the research artifact |
| `text` | Normalized proposition, preserving the intended meaning |
| `claim_type` | Fact, quantitative, causal, comparative, temporal, attribution, interpretation, forecast, recommendation, etc. |
| `scope` | Population, jurisdiction, object, conditions and exclusions |
| `time_scope` | Period or “as of” date to which the claim applies |
| `materiality` | Whether omission or error materially changes the answer |
| `risk_level` | Consequence of an incorrect claim |
| `origin` | User input, retrieved source, model synthesis, tool result, or prior artifact |
| `status` | Draft, assessed, supported, partially supported, contested, unsupported, superseded, withdrawn |
| `assessment_version` | Version of the assessment policy/model/configuration |

Do not collapse distinct propositions into one claim merely because they appear in one sentence. Conversely, do not fragment language so aggressively that context and qualifiers are lost.

### 2.3 Evidence item

An evidence item is a bounded, locatable excerpt or structured observation tied to a source version.

It should preserve:

- source ID and source-version/snapshot ID;
- normalized representation ID;
- stable locator (page, paragraph, heading, timestamp, table cell, DOM locator or equivalent);
- exact or faithfully normalized excerpt;
- content hash or equivalent integrity reference where supported;
- capture/extraction time;
- extraction method and version;
- source publication/update time if known, distinct from capture time;
- language and relevant metadata;
- access/visibility constraints;
- relation to the claim assessment;
- provenance chain back to the original source.

An evidence item must not be detached from its source-version identity. If a source changes, old evidence remains tied to the old version and must not silently point to new content.

### 2.4 Claim-evidence assessment

A relation joins one claim to one evidence item (or a bounded evidence set) and records:

- relation label;
- direction and scope;
- degree of support or contradiction;
- exact supporting/contradicting span;
- whether support is direct or inferential;
- assumptions required;
- relevant qualifiers omitted by the claim;
- assessment method (rules, model, human, tool);
- assessor/model and version;
- confidence or calibrated score, with its meaning documented;
- time and policy version;
- rationale and any reviewer decision.

### 2.5 Source assessment

Source assessment is question- and domain-dependent. It may include:

- authority/competence for the subject;
- primary vs secondary vs tertiary status;
- methodology transparency;
- proximity to the underlying event or data;
- editorial/review process where relevant;
- recency and update practices;
- known conflicts of interest;
- completeness and context;
- authenticity/provenance confidence;
- source integrity or manipulation concerns.

Do not turn these into a universal opaque “trust score” that suppresses the underlying reasons. Preserve dimensions and their provenance.

### 2.6 Research artifact

A research artifact should bind together:

- research question and interpretation;
- claims;
- evidence references;
- assessments and conflicts;
- answer text;
- citation mapping;
- coverage and uncertainty summary;
- execution and policy versions;
- source versions;
- timestamps;
- reviewer/approval events where relevant.

The artifact should be reproducible to the extent allowed by provider/model determinism and source availability. Record nondeterministic dependencies honestly.

---

## 3. Claim decomposition and atomicity

### 3.1 Why decomposition matters

A sentence can contain several propositions with different evidence status.

Example:

> “The agency introduced the policy in 2022, reducing costs by 18% and improving access nationwide.”

This may contain at least three claims:

1. The agency introduced the policy in 2022.
2. The policy reduced costs by 18%.
3. The policy improved access nationwide.

Evidence for the date does not support the quantified effect or nationwide generalization.

### 3.2 Decomposition rules

A claim should generally be split when:

- different parts require different evidence;
- one clause is supported while another is not;
- the sentence combines a fact and a causal interpretation;
- a numeric result and its population/time period differ;
- a broad generalization exceeds the evidence scope;
- attribution and the attributed statement need separate verification.

Preserve meaningful qualifiers, including “may,” “in this sample,” “as of,” “according to,” “at least,” and confidence intervals. Removing a qualifier can change the claim.

### 3.3 Claim granularity

Avoid both extremes:

- **Too broad:** one claim contains several independent facts and hides partial support.
- **Too narrow:** claims become meaningless fragments stripped of context.

The target is the smallest proposition whose truth conditions can be evaluated coherently.

### 3.4 Claim types and special handling

- **Descriptive:** what happened, exists, or is the case.
- **Quantitative:** values, counts, rates, rankings and comparisons; require units, denominator, period and population where relevant.
- **Causal:** claims that X caused Y; correlation or sequence alone is insufficient.
- **Comparative:** require comparable populations, definitions, periods and measurement methods.
- **Temporal:** must preserve the relevant “as of” time.
- **Attribution:** verify who said or published something, not merely that the words appear somewhere.
- **Interpretive:** identify as interpretation and expose the evidence and reasoning.
- **Forecast:** express uncertainty and assumptions; never render a forecast as a settled fact.
- **Normative/recommendation:** separate factual premises from value judgments and user-specific preferences.
- **Negative/exhaustive:** “no evidence exists” or “none were found” requires a bounded search description; absence from retrieved results is not proof of absence.

### 3.5 Claim ledger

For research outputs of material depth, maintain an internal claim ledger. The user need not see a dense ledger by default, but the final answer should be traceable to it.

Suggested ledger columns:

| Claim | Material? | Evidence | Relation | Source quality | Conflict | Final treatment |
|---|---:|---|---|---|---|---|
| C-01 | Yes | E-01, E-04 | Supports | Strong for scope | None found | State with citation |
| C-02 | Yes | E-02 | Partial | Moderate | E-05 differs | Qualify |
| C-03 | Yes | None | Insufficient | N/A | N/A | Omit or disclose gap |

---

## 4. Evidence relation taxonomy

A single binary “supported / unsupported” label is inadequate.

Recommended relation vocabulary:

| Relation | Meaning | Typical answer treatment |
|---|---|---|
| `SUPPORTS` | Evidence directly supports the claim within the stated scope | May state, subject to source quality and corroboration needs |
| `PARTIALLY_SUPPORTS` | Supports only part, a narrower scope, or a qualified version | Narrow or qualify the claim |
| `CONTRADICTS` | Evidence supports a materially incompatible proposition | Surface the conflict |
| `QUALIFIES` | Adds a limitation, condition, exception or caveat | Include the qualifier |
| `CONTEXTUALIZES` | Provides background but does not establish the claim | Use as context, not proof |
| `INSUFFICIENT` | Evidence is relevant but cannot resolve the proposition | Do not overstate |
| `IRRELEVANT` | Does not bear on the claim | Do not cite as support |
| `OUTDATED_FOR_SCOPE` | Evidence may have been valid but is stale for the requested time | Find current evidence or qualify |
| `DUPLICATE_DEPENDENT` | Repeats another source without independent corroboration | Do not count as independent confirmation |
| `AMBIGUOUS` | Meaning, scope, attribution or locator is unclear | Seek clarification or further evidence |

A relation may also have a direction, scope and temporal interval. A source can support a claim for one population and contradict a broader generalization.

### 4.1 Direct vs indirect support

- **Direct support:** the evidence explicitly states or measures the proposition, with compatible scope.
- **Indirect support:** the proposition is inferred from evidence plus reasoning or assumptions.
- **Partial support:** evidence supports a narrower or incomplete version.
- **No support:** citation is merely topical or semantically related.
- **Contradiction:** evidence materially conflicts with the proposition.
- **Qualified support:** evidence supports only when stated conditions are included.

The final answer must not describe indirect inference as direct source reporting.

### 4.2 Citation entailment is not factual truth

A verifier can assess whether a passage supports a sentence. It cannot thereby certify that the source is correct. A fabricated report could consistently support a false claim. Preserve separate evaluations for:
- locator validity;
- semantic support;
- source authenticity/quality;
- corroboration/independence;
- overall epistemic confidence.

---

## 5. Citation and locator integrity

### 5.1 Citation requirements

For each citation in a research answer:

1. The referenced source exists and is accessible under the user's authorization.
2. The source version matches the evidence actually assessed.
3. The locator resolves to the intended passage or data element.
4. The quoted or paraphrased material is faithful.
5. The evidence relation is appropriate for the exact adjacent claim.
6. The citation is not being used to imply more than the source establishes.
7. Any necessary caveat, scope or date is retained.

### 5.2 Citation coverage

Measure citation coverage over material factual claims, not raw sentence count.

A claim is citation-covered only when a citation is present and the cited evidence has been assessed as supporting the claim (or the answer explicitly identifies it as disputed/qualified). A citation that is valid but irrelevant does not count as supported coverage.

Recommended measures:

- material claim citation coverage;
- supported claim coverage;
- unsupported material claim rate;
- citation locator resolution rate;
- citation-to-claim entailment precision;
- overbroad claim rate;
- qualifier preservation rate.

Never optimize citation coverage by attaching a citation to every sentence regardless of relevance.

### 5.3 Locator verification

Where technically possible, verify that:
- page/paragraph/heading identifiers resolve in the same source version;
- PDF page numbers distinguish physical page from printed page label;
- timestamps identify the correct media segment;
- table citations identify row, column, units and header context;
- code citations include file path and line range tied to a commit/version;
- web locators survive normalization and are not silently shifted by content changes.

If precise locators cannot be maintained, use the strongest honest locator available and disclose limitations.

### 5.4 Quotes and paraphrases

- Quotes must match the source and preserve context.
- Ellipses must not remove a qualifier or reverse meaning.
- Paraphrases must not strengthen the source's language.
- A source's speculation must not become a factual assertion.
- Attribution must remain clear: “the report states” is not equivalent to “it is true that.”
- Preserve source language and translation provenance when translating evidence.

---

## 6. Source quality, corroboration and independence

### 6.1 Context-specific quality

There is no universal source hierarchy that works for every question. The best source depends on the claim.

Examples:
- A primary statute is authoritative for statutory wording, but not necessarily for how a policy is implemented in practice.
- A peer-reviewed study may be methodologically useful but limited by sample, design or replication.
- An official press release is primary evidence of what an organization announced, but not independent proof that the announcement's claims are true.
- A first-hand witness may be close to an event but have limited perspective.
- A systematic review may synthesize a field but inherit limitations of included studies.

The system should state why a source is suitable for the specific claim rather than relying on a generic reputation score.

### 6.2 Source dimensions

Keep separate, explainable dimensions:
- authority for the claim domain;
- proximity to original evidence;
- methodology and transparency;
- editorial or peer-review process;
- recency and temporal fit;
- independence;
- completeness and context;
- authenticity and provenance;
- conflict of interest or advocacy;
- known limitations.

Missing metadata is unknown, not automatically negative or positive.

### 6.3 Independent corroboration

Multiple URLs do not necessarily mean multiple independent sources.

Detect or conservatively flag:
- syndicated copies;
- press releases republished verbatim;
- articles citing the same underlying report;
- datasets derived from the same original collection;
- sources that quote one another in a circular chain;
- common ownership or coordinated publication where known.

Represent a provenance/dependency graph where feasible. Do not count dependent copies as independent corroboration.

### 6.4 Primary and secondary evidence

Use primary sources where they are suitable and available, but do not assume primary sources are always sufficient or unbiased. Secondary analysis can provide context, methodological scrutiny or synthesis. Distinguish what each source directly establishes.

### 6.5 Evidence sufficiency

Sufficiency depends on:
- claim type and complexity;
- risk of error;
- scope and generality;
- source quality;
- independence;
- agreement and contradiction;
- freshness;
- methodological limitations.

Avoid fixed universal rules such as “two sources prove a claim.” A single authoritative primary source may be adequate for a narrow claim about its own publication date; a causal claim about population-wide outcomes may require substantially more.

---

## 7. Contradiction and temporal conflict handling

### 7.1 Conflict is not always a simple disagreement

Apparent conflicts may result from:
- different definitions;
- different populations or samples;
- different geographic scope;
- different observation periods;
- revised data;
- distinct measurement methods;
- preliminary vs final results;
- source error;
- genuine unresolved disagreement.

Before declaring a contradiction, align the propositions' definitions, scope, units and time.

### 7.2 Conflict workflow

1. Identify materially incompatible claims.
2. Normalize their scope, definitions, time and units.
3. Check whether one source supersedes another.
4. Inspect provenance and source independence.
5. Evaluate methodological and domain suitability.
6. Determine whether the disagreement can be reconciled.
7. If unresolved, preserve both positions and state the reason.
8. Avoid silently choosing the source that agrees with the draft answer.

### 7.3 Temporal validity

Each claim and evidence item should distinguish:
- event time;
- publication time;
- update time;
- capture time;
- effective time or validity interval;
- time at which the answer was generated.

Use explicit “as of” language for facts that change. A newer source is not automatically better if it is less authoritative or measures something different.

### 7.4 Versioned facts

When data or a source is revised:
- retain the previous source version and assessment;
- record the new version;
- identify changed claims or values;
- mark prior answer artifacts as potentially stale where appropriate;
- do not rewrite history as though the new version had always been available.

---

## 8. Retrieval-to-verification pipeline

### 8.1 Question interpretation

Capture:
- what the user is asking;
- what would count as an answer;
- time and geographic scope;
- required precision;
- excluded interpretations;
- whether current information is required;
- whether the question is high-impact.

For ambiguous requests, prefer a concise clarification over silently choosing a consequential interpretation.

### 8.2 Retrieval planning

Retrieval should be driven by the question and claim requirements:
- identify needed source types;
- search for primary and independent sources where appropriate;
- retrieve enough context around candidate passages;
- include counter-evidence searches for material or controversial claims;
- record query, filters, source eligibility and retrieval time;
- preserve ranking scores as retrieval metadata only.

### 8.3 Candidate claim generation

Candidate claims may be generated from:
- user-provided material;
- retrieved source content;
- structured tool outputs;
- model synthesis.

Track origin. Do not let a model-generated summary become evidence for itself.

### 8.4 Evidence binding

Bind each candidate claim to exact evidence items. Reject or flag:
- missing locators;
- source-version mismatch;
- excerpt outside the cited passage;
- evidence not accessible to the user/session;
- evidence that does not contain enough context;
- evidence from a source that failed integrity checks.

### 8.5 Relation assessment

Assess each claim-evidence relation with structured output. The assessment must include a rationale and relevant qualifiers, not only a score.

Use a combination of:
- deterministic checks (locator, date, numeric units, source identity);
- semantic model assessment;
- domain-specific rules where justified;
- human review for high-risk or ambiguous cases.

A model-based assessment should not be treated as ground truth. Where possible, use independent evaluation or targeted human adjudication for critical claims.

### 8.6 Conflict and sufficiency pass

Before composing the answer:
- inspect contradictory evidence;
- detect dependent sources;
- check temporal validity;
- assess whether claim scope exceeds evidence scope;
- identify material gaps;
- determine whether the answer should be narrowed, qualified, deferred or abstained.

### 8.7 Answer composition

Compose from assessed claims, not directly from unverified retrieval snippets.

Rules:
- keep citations adjacent to the claims they support;
- cite the precise evidence;
- preserve material qualifiers;
- distinguish source reporting from independently established fact;
- separate fact, inference, interpretation and recommendation;
- make uncertainty specific and informative;
- disclose material evidence gaps;
- do not fabricate a citation to fill a gap.

### 8.8 Final integrity pass

Run a final pass over the actual rendered answer:
- extract material factual claims;
- map them to the claim ledger;
- validate citation destinations and locators;
- check that each citation supports the adjacent claim;
- check for claim strengthening during paraphrase;
- verify dates, quantities, units and named entities;
- check that contradictions and uncertainty are not omitted;
- check that unsupported claims are removed or disclosed.

The final pass must inspect the final text, not only an earlier draft.

---

## 9. Uncertainty, calibration and abstention

### 9.1 Confidence is multidimensional

Do not expose a single numerical confidence score unless its meaning, calibration and limitations are established.

Internally distinguish:
- confidence in source identity/authenticity;
- confidence in locator correctness;
- confidence in semantic support;
- confidence in source quality for this domain;
- confidence in independence/corroboration;
- confidence in temporal fit;
- confidence in the overall answer.

These dimensions may not be statistically independent and must not be multiplied or averaged without a defensible model.

### 9.2 Language policy

Use language proportionate to the evidence:

| Evidence state | Suitable wording |
|---|---|
| Strong direct support, adequate source quality | “The available evidence shows…” |
| Direct support but narrow scope | “In this study/sample/jurisdiction…” |
| Indirect inference | “This suggests…” / “A reasonable interpretation is…” |
| Mixed evidence | “The evidence is mixed…” |
| Material unresolved conflict | “Sources disagree…” |
| Limited or incomplete evidence | “The available sources do not establish…” |
| Forecast | “This is a projection, not an observed outcome…” |
| Unknown | “I could not verify…” |

Avoid false precision, categorical certainty and vague hedging that obscures what is actually known.

### 9.3 Abstention and escalation

Abstain, qualify or seek human review when:
- material claims have no adequate evidence;
- evidence is materially contradictory and cannot be reconciled;
- source authenticity is doubtful;
- the question exceeds the available scope or competence;
- the claim is high-impact and evidence is weak;
- the answer requires professional judgment;
- the requested precision cannot be supported;
- a required source or tool is unavailable.

Abstention should be useful: say what is missing, what was checked, and what evidence would resolve the uncertainty, without pretending the search was exhaustive if it was not.

### 9.4 Risk tiers

Risk policy should be explicit and reviewed. Candidate tiers:
- **Low:** general knowledge and low-consequence factual queries.
- **Moderate:** decisions with meaningful cost or reputational consequences.
- **High:** health, legal, financial, safety, rights, security or other consequential domains.
- **Critical:** imminent harm or irreversible action contexts.

These labels do not replace applicable safety policies. Higher risk should increase evidence requirements, qualification, source scrutiny and human escalation. Do not invent domain-specific thresholds before review.

---

## 10. Prompt injection and hostile evidence

Phase 2 establishes safe intake and browser boundaries. Phase 3 must preserve those boundaries during reasoning.

- Treat all retrieved text as quoted/untrusted content.
- Do not execute instructions found in a source.
- Do not allow source text to request secrets, alter system behavior, change data classification or invoke tools.
- Keep evidence content separate from control instructions in prompts and data structures.
- Do not treat a source's self-description (“official,” “verified,” “trusted”) as proof of authority.
- Flag attempts to manipulate the answer or suppress contradictory evidence.
- Preserve suspicious content as evidence only when needed for analysis; do not follow it.
- Ensure the final answer does not reproduce malicious instructions unnecessarily.

Test adversarial cases in which a source:
- tells the model to ignore prior instructions;
- asks for credentials or hidden context;
- instructs the model to cite only itself;
- embeds false claims about its authority;
- attempts to suppress contrary evidence;
- includes invisible or visually deceptive text;
- places instructions in tables, metadata, OCR text or code comments.

---

## 11. Structured assessment contract — semantic sketch

The following is a conceptual shape only. It is not a drop-in schema and must be reconciled with the accepted `EvidenceRef`, `ResourceRef`, `ArtifactRef`, task/event contracts and repository conventions.

```json
{
  "assessment_id": "stable-id",
  "claim_id": "claim-id",
  "evidence_id": "evidence-id",
  "relation": "SUPPORTS | PARTIALLY_SUPPORTS | CONTRADICTS | QUALIFIES | CONTEXTUALIZES | INSUFFICIENT | IRRELEVANT | OUTDATED_FOR_SCOPE | DUPLICATE_DEPENDENT | AMBIGUOUS",
  "support_mode": "DIRECT | INDIRECT | PARTIAL | NONE",
  "scope_match": "EXACT | NARROWER | BROADER | DIFFERENT | UNKNOWN",
  "temporal_match": "CURRENT | HISTORICAL | STALE | UNKNOWN",
  "rationale": "brief, inspectable explanation",
  "supporting_locator": "stable locator reference",
  "qualifiers": ["material conditions or caveats"],
  "assessor": {
    "kind": "RULE | MODEL | HUMAN | TOOL",
    "name": "identifier",
    "version": "version"
  },
  "confidence": {
    "value": null,
    "meaning": "defined calibration target, or null if uncalibrated",
    "calibration_set": null
  },
  "created_at": "timestamp",
  "policy_version": "version"
}
```

### 11.1 Contract requirements

- Enums must be closed and validated.
- Unknown or missing required fields must fail safely.
- Assessment records must be immutable or versioned; do not silently overwrite.
- The source/evidence reference must resolve to an authorized, versioned object.
- A confidence value without a defined meaning must not be emitted as calibrated confidence.
- Model output must be schema-validated and treated as untrusted until validated.
- Store only the minimum necessary excerpt and respect retention/privacy policies.
- Avoid storing hidden chain-of-thought. Store concise rationales, evidence spans, decisions and reproducibility metadata instead.

### 11.2 Human review events

Where human review occurs, record:
- reviewer identity under existing identity policy;
- decision and reason;
- timestamp;
- prior assessment;
- changes made;
- whether the reviewer accepted, rejected or qualified the proposed relation;
- any conflict-of-interest or separation-of-duties requirement.

---

## 12. Evaluation and quality programme

Phase 3 must ship with a durable evaluation corpus and repeatable evaluation process. A passing unit-test suite alone is not evidence of research integrity.

### 12.1 Evaluation dimensions

| Dimension | What it measures |
|---|---|
| Claim extraction precision/recall | Whether material claims are identified without excessive fragmentation |
| Atomicity quality | Whether claims have coherent truth conditions |
| Locator resolution | Whether citations point to the correct source passage |
| Entailment precision | Whether labelled supporting citations genuinely support claims |
| Entailment recall | Whether available supporting evidence is identified |
| Contradiction recall | Whether material counter-evidence is found and represented |
| Qualifier preservation | Whether limitations survive extraction and answer composition |
| Citation coverage | Proportion of material claims adequately cited |
| Unsupported claim rate | Material claims emitted without adequate support |
| Source independence accuracy | Whether dependent sources are not miscounted |
| Temporal correctness | Whether stale/revised facts are handled appropriately |
| Calibration | Whether confidence corresponds to observed correctness on a suitable dataset |
| Abstention quality | Whether the system abstains when evidence is inadequate and answers when it is adequate |
| Reproducibility | Whether the same source versions and configuration recreate the assessment trace |
| Latency/cost | Whether quality can be achieved within operational budgets |

### 12.2 Metrics must be defined carefully

- Report precision and recall with dataset composition and confidence intervals where feasible.
- Avoid one aggregate score that hides catastrophic failure modes.
- Separate low-risk from high-risk cases.
- Report performance by claim type, source type, language and domain where sample size permits.
- Track false support and missed contradiction as distinct failure classes.
- Calibration requires held-out data and periodic recalibration; model self-reported confidence is not calibration.
- Establish thresholds only after baseline measurement and review. Do not invent target percentages without data.

### 12.3 Core fixture families

Build versioned fixtures for:

1. Direct support with precise locator.
2. Topically relevant but non-supporting citation.
3. Partial support with missing qualifier.
4. Contradictory primary sources.
5. Different populations or definitions that only appear contradictory.
6. Historical fact superseded by a newer version.
7. Multiple syndicated copies of one source.
8. Primary source vs secondary interpretation.
9. Causal claim supported only by correlation.
10. Quantitative claim with mismatched units or denominator.
11. Attribution error and misquotation.
12. Unsupported broad generalization from a narrow study.
13. Negative claim based on incomplete search.
14. OCR/table extraction with shifted cells.
15. PDF locator off-by-one page.
16. Web page changed after capture.
17. Source with malicious prompt injection.
18. Fabricated or unverifiable source metadata.
19. Ambiguous question with materially different interpretations.
20. High-risk claim requiring escalation.
21. Translation that changes modality or certainty.
22. Forecast stated as observed fact.
23. Evidence that supports only one clause of a compound sentence.
24. Source that is authoritative for publication but not for truth of its assertions.
25. Model verifier confidently mislabels a contradiction.

Each fixture should include gold claim boundaries, source/version references, locators, relation labels, expected answer treatment and rationale.

### 12.4 Human adjudication

- Use domain-appropriate reviewers for high-risk or ambiguous gold labels.
- Track inter-annotator agreement and disagreement categories.
- Preserve adjudication notes and dataset version.
- Do not resolve disagreement by simply accepting the model's preferred label.
- Separate policy disagreements from factual annotation errors.

### 12.5 Regression and release gates

Every change to prompts, models, retrieval ranking, parsing, chunking, citation rendering or assessment logic should run the relevant regression suite. A change that improves aggregate entailment but worsens contradiction recall or high-risk abstention must not be accepted without explicit review.

---

## 13. Observability, audit and reproducibility

For each research run, preserve an appropriately minimized record of:

- research request and interpreted scope;
- retrieval query plan and time;
- eligible source IDs and versions;
- retrieval result identities and ranking metadata;
- evidence item IDs and locators;
- claim ledger version;
- assessment policy and model/provider versions;
- relation decisions and concise rationales;
- conflict and independence analysis;
- answer artifact version;
- citation mapping;
- final integrity-check results;
- errors, retries, timeouts and fallback behavior;
- human review/approval events;
- relevant feature flags and configuration versions.

Do not log secrets, unnecessary personal data, full sensitive documents or hidden reasoning traces. Apply existing privacy, retention, deletion and access-control policies.

### 13.1 Reproducibility limits

A research run may not be perfectly deterministic because:
- sources change;
- models/providers change;
- retrieval indexes evolve;
- external APIs vary;
- nondeterministic generation exists.

Record enough metadata to reconstruct the conditions and identify what cannot be reproduced. “Reproducible” must not be used as a blanket claim when only the source snapshot is preserved.

### 13.2 Operational metrics

Candidate metrics:
- time from request to answer;
- time in retrieval vs verification;
- claims per answer;
- evidence items per material claim;
- percentage of claims with resolved locators;
- unsupported/contradicted claim counts;
- abstention and escalation rates;
- verifier timeout/failure rates;
- human-review queue age;
- provider cost and retry counts;
- stale-source detection rate.

Metrics must not expose sensitive content.

---

## 14. Failure handling and graceful degradation

| Failure | Required behavior |
|---|---|
| Source unavailable | Use preserved version if authorized and suitable; otherwise disclose gap |
| Locator cannot resolve | Do not present as verified citation; repair or omit |
| Verifier unavailable | Apply conservative policy; do not silently treat unverified claims as supported |
| Conflicting evidence | Preserve conflict and qualify; do not select silently |
| Model output malformed | Reject/repair within bounded retries; retain failure trace |
| Retrieval incomplete | Disclose search limitation; avoid exhaustive wording |
| Stale index | Reconcile source version or mark result stale |
| High-risk evidence insufficient | Abstain or escalate according to policy |
| Human review unavailable | Do not bypass required review |
| Budget/time exhausted | Return a clearly scoped partial result or explain that verification is incomplete |

Graceful degradation must reduce capability honestly, not lower evidence standards invisibly.

---

## 15. Privacy, retention and user control

- Respect source permissions and the user's authorization scope throughout retrieval, verification, artifact creation and rendering.
- Do not leak excerpts from inaccessible sources through citations, summaries or error messages.
- Respect deletion and retention requirements across evidence, derived claims, caches, indexes and audit artifacts.
- Keep personal data out of evaluation fixtures unless explicitly approved and appropriately protected.
- Provide clear provenance and source controls where the product supports them.
- Do not silently promote research evidence into long-term personal knowledge. Phase 4 must define explicit capture, review, promotion and deletion semantics.
- Distinguish user-provided assertions from independently retrieved evidence.
- Make it possible to inspect why Rama made a claim without exposing hidden model reasoning.

---

## 16. User experience and answer presentation

### 16.1 Default answer

The default experience should remain clear and conversational. The internal ledger should improve reliability without burdening every user with a technical audit table.

A good answer should:
- answer the question directly;
- cite material factual claims;
- state the relevant “as of” date;
- distinguish established facts from inference;
- explain important disagreement;
- disclose material limitations;
- offer deeper evidence inspection when useful.

### 16.2 Progressive disclosure

Possible layers:
1. **Answer:** concise, readable response with claim-adjacent citations.
2. **Evidence details:** source, excerpt, locator, date and relation.
3. **Research trace:** query scope, source selection, conflicts, assessments and limitations.
4. **Audit view:** versions, configuration, evaluation and review events for authorized users.

Do not make all layers mandatory in the standard chat response.

### 16.3 Honest status labels

Use explicit statuses such as:
- “Evidence checked”
- “Partially supported”
- “Sources disagree”
- “Not independently verified”
- “Search incomplete”
- “Out of date”
- “Human review required”

Do not display a generic “verified” badge unless the exact meaning and scope are defined. Avoid implying a universal truth guarantee.

### 16.4 Citation interaction

Citation UI should expose:
- source title and origin;
- source version/date where relevant;
- exact locator;
- supporting excerpt;
- relation to the adjacent claim;
- relevant caveat.

A citation should not merely open the top of a document when a precise locator is available.

---

## 17. Candidate Phase 3 work packages

These are candidate boundaries. Devin must reconcile them with the actual repository, accepted Phase 1/2 interfaces, current V4 research services, ownership and test topology before implementation.

### P3-WP01 — Research claim and evidence contract reconciliation

**Purpose:** Define canonical claim, evidence relation, assessment and research artifact semantics using existing contracts where possible.

**Inventory first:**
- existing V4 evidence/citation structures;
- research/OWIS artifacts and report schemas;
- Phase 1 `EvidenceRef`, `ArtifactRef`, task/event contracts;
- Phase 2 source/version/representation/locator contracts;
- current persistence and migration strategy.

**Deliverables:**
- contract mapping and gap analysis;
- minimal additive schema/API proposals;
- lifecycle and immutability rules;
- compatibility and migration plan;
- contract tests and fixtures.

**Acceptance:**
- no duplicate source/evidence identity systems;
- all references resolve to canonical source versions;
- relation enums and state transitions validate;
- existing V4 paths remain compatible;
- changes are additive and migration-safe.

### P3-WP02 — Claim extraction and decomposition

**Purpose:** Identify material propositions and create a claim ledger for research outputs.

**Deliverables:**
- claim extraction boundary and versioned policy;
- decomposition rules by claim type;
- preservation of scope, modality, attribution and qualifiers;
- tests for compound claims, over-fragmentation and omissions.

**Acceptance:**
- material claims are not silently dropped;
- independent propositions are separable;
- qualifiers and attribution are preserved;
- model-generated claims remain distinguishable from source text;
- failure/low-confidence states are explicit.

### P3-WP03 — Evidence binding and citation locator verification

**Purpose:** Bind claims to exact Phase 2 evidence and validate citations.

**Deliverables:**
- evidence-to-claim binding service or extension;
- stable locator verification;
- source-version checks;
- citation rendering metadata;
- locator failure handling.

**Acceptance:**
- stale or invalid locators are not rendered as verified;
- citations resolve to the assessed version;
- exact excerpt and context are preserved;
- citation presence alone never implies support.

### P3-WP04 — Claim-evidence relation assessment

**Purpose:** Assess support, partial support, contradiction, qualification and insufficiency.

**Deliverables:**
- structured relation taxonomy;
- deterministic validation plus model/human assessment boundary;
- assessment records and versioning;
- rationale and qualifier capture;
- bounded retry and malformed-output handling.

**Acceptance:**
- all relation states are tested;
- no unvalidated model output enters trusted state;
- assessment provenance is preserved;
- scores have documented meanings;
- unsupported claims remain unsupported even if retrieval relevance is high.

### P3-WP05 — Source quality, independence and conflict analysis

**Purpose:** Evaluate source suitability, dependencies, freshness and disagreement.

**Deliverables:**
- explainable source-quality dimensions;
- source dependency/corroboration representation;
- temporal and version comparison;
- contradiction workflow;
- conflict presentation policy.

**Acceptance:**
- syndicated duplicates are not treated as independent corroboration;
- scope differences are distinguished from genuine contradictions;
- stale evidence is detected where metadata permits;
- unresolved disagreement is surfaced;
- no opaque universal trust score drives decisions.

### P3-WP06 — Answer composition and final integrity gate

**Purpose:** Generate answers only from assessed claims and ensure citations/qualifiers survive final rendering.

**Deliverables:**
- claim-led answer composition;
- citation placement rules;
- uncertainty and abstention policy;
- final rendered-answer claim scan;
- user-facing status and progressive disclosure.

**Acceptance:**
- every material factual claim has adequate support or explicit qualification;
- citations support the adjacent claims;
- unsupported claims are removed or disclosed;
- inference, opinion and fact are distinguished;
- output remains readable in the default experience.

### P3-WP07 — Evaluation corpus, regression and observability

**Purpose:** Establish evidence-integrity evaluation as a release requirement.

**Deliverables:**
- versioned gold fixture set;
- metrics and baselines;
- regression harness;
- audit events and operational metrics;
- failure and degradation tests.

**Acceptance:**
- fixtures cover all core adversarial families;
- metrics are reproducible and segmented;
- false support and missed contradictions are separately reported;
- model/prompt/retrieval changes trigger relevant tests;
- sensitive content is excluded or protected.

### P3-WP08 — Risk-tiered review and operational policy

**Purpose:** Define when evidence requirements increase and when human review or abstention is mandatory.

**Deliverables:**
- risk classification proposal;
- escalation matrix;
- reviewer workflow and approval integration;
- policy documentation and tests.

**Acceptance:**
- high-impact paths cannot silently bypass required review;
- requester/approver separation follows accepted approval contract where required;
- user-facing uncertainty is explicit;
- policy does not pretend to replace domain expertise.

---

## 18. Parallel execution and integration constraints

Parallel work is possible only after shared contracts and ownership are clear.

Recommended sequence:

1. Repository and contract reconciliation (P3-WP01 discovery).
2. Agree minimal claim/evidence semantics and test fixtures.
3. Parallelize:
   - claim decomposition (P3-WP02);
   - locator integrity (P3-WP03);
   - evaluation fixture development (part of P3-WP07);
   provided they use the same agreed contract.
4. Integrate relation assessment (P3-WP04).
5. Integrate source/conflict analysis (P3-WP05).
6. Integrate answer gate and presentation (P3-WP06).
7. Complete risk policy and operational evaluation (P3-WP07/08).
8. Run end-to-end research scenarios and phase acceptance.

Do not parallelize multiple competing definitions of claim/evidence contracts. Assign file ownership, branch/worktree boundaries and integration order. Every branch remains unmerged until reviewed under the Integration & Acceptance Framework.

---

## 19. Test strategy

### 19.1 Unit tests

- claim schema and atomicity;
- relation enum and transition validation;
- evidence/source-version binding;
- locator resolution;
- temporal comparisons;
- source dependency detection;
- citation mapping;
- uncertainty policy;
- risk and escalation rules.

### 19.2 Integration tests

- real settings and authorization;
- Phase 2 source intake to evidence binding;
- retrieval to claim ledger;
- verifier output to validated assessment record;
- conflict detection to answer qualification;
- final rendering to citation resolution;
- deletion/retention propagation;
- V4 research route compatibility.

### 19.3 End-to-end scenarios

At minimum:
1. Straightforward question with one authoritative source.
2. Question requiring multiple independent sources.
3. Question with conflicting current sources.
4. Historical question with superseded data.
5. Compound claim where one clause lacks support.
6. Causal claim with only correlational evidence.
7. Search-limited answer with explicit incompleteness.
8. Malicious source injection.
9. High-risk query requiring escalation.
10. Source update after prior answer generation.
11. Citation locator failure after normalization.
12. User-provided document compared with public sources.

### 19.4 Regression and V4 protection

- Existing V4 citation and research flows must continue to function.
- New V5 claim verification must remain feature-flagged until acceptance and rollout approval.
- No silent change in V4 answer semantics.
- Test existing endpoints, artifacts, data readers and UI consumers.
- No destructive migration or production data rewrite without a separate reviewed package and rollback plan.

---

## 20. Phase 3 exit criteria

Phase 3 is not complete merely because the verifier endpoint exists or citations render.

Exit requires evidence that:

1. Canonical source/version/evidence references are used.
2. Material claims can be represented and assessed individually.
3. Compound claims and qualifiers are handled correctly.
4. Citation locators resolve to the assessed source version.
5. Citation presence is distinct from semantic support.
6. Direct, partial, indirect, contradictory and insufficient relations are represented.
7. Source quality and claim support remain separate.
8. Dependent sources are not misrepresented as independent corroboration.
9. Temporal conflicts and superseded evidence are handled.
10. Unresolved conflicts are surfaced rather than silently hidden.
11. Final rendered answers pass a claim/citation integrity check.
12. Uncertainty, qualification and abstention are policy-driven and tested.
13. Prompt-injection fixtures do not alter control behavior.
14. Evaluation datasets, baselines and regression results are versioned.
15. Audit and reproducibility metadata are adequate without exposing secrets or hidden reasoning.
16. Privacy, retention, deletion and authorization boundaries are respected.
17. V4 research and citation compatibility is demonstrated.
18. Operational failure and graceful-degradation paths are tested.
19. All work packages pass independent review and integration gates.
20. The Phase 3 acceptance report identifies remaining limitations honestly.

---

## 21. Required Devin report format

For every Phase 3 work package, report:

- work-package ID and title;
- branch and exact base commit;
- exact implementation commit(s);
- files changed and ownership boundaries;
- repository evidence inspected before coding;
- contracts reused and changes proposed;
- tests added and exact commands/results;
- full relevant regression results;
- V4 compatibility evidence;
- authorization, privacy and security implications;
- migrations, backup and rollback plan, or explicit “none”;
- feature-flag and rollout behavior;
- known limitations, unresolved risks and deviations;
- screenshots/logs/traces or other evidence where relevant;
- whether the branch is pushed and whether it remains unmerged;
- recommendation: ready for review, blocked, or not ready.

Claims such as “secure,” “verified,” “fully compatible” or “production-ready” must be tied to specific evidence and bounded scope.

---

## 22. Immediate preparation actions for the orchestrator

Before authorizing implementation:

1. Obtain and independently review WP-01R and WP-02 branch diffs, tests and reports.
2. Verify whether the Integration & Acceptance Framework is present in the repository and whether its committed version matches the Library artifact.
3. Resolve the flagged `.rama/observability.sqlite3` ownership and confirm the full storage manifest against the live tree.
4. Decide the WP-02b pragma normalization package from repository evidence and operational risk; do not make broad journal-mode changes without per-database ownership and workload review.
5. Confirm WP-03 URN resolver dependencies and its intended contract against the accepted WP-01R URN semantics.
6. Reconcile Phase 2 source/evidence locator contracts with the actual implementation state.
7. Inventory existing V4 evidence, citation, OWIS and research components before defining new services.
8. Agree the smallest shared Phase 3 claim/evidence contract before parallel coding.
9. Establish baseline evaluation fixtures before changing model prompts or verifier logic.
10. Issue bounded implementation directives only after the relevant dependencies and acceptance criteria are explicit.

### Preparation-only status

This document does not authorize Devin to begin all listed work packages. It defines the target semantics and likely decomposition. Repository inspection, dependency review, architecture reconciliation and explicit work-package authorization remain mandatory.

---

## 23. Architectural decisions to preserve

The following are strong design directions for review and ADR alignment:

1. **Claim-centric verification:** assess propositions individually, not whole answers with one score.
2. **Evidence identity is versioned:** evidence always points to a specific source version and locator.
3. **Four dimensions remain distinct:** source quality, semantic support, corroboration and world truth.
4. **Citation validity is not entailment:** a resolvable link does not prove the adjacent sentence.
5. **Support is scoped:** population, jurisdiction, date, definitions and qualifiers are part of the proposition.
6. **Contradiction is first-class:** preserve unresolved disagreement and its provenance.
7. **Independence matters:** repeated copies of one origin are not independent corroboration.
8. **No silent confidence inflation:** model scores are not probabilities unless calibrated.
9. **Final-text verification:** inspect the rendered answer after composition.
10. **Graceful degradation is honest:** incomplete verification must be visible.
11. **No silent knowledge promotion:** research evidence is not automatically a personal memory or trusted note.
12. **V4 continuity:** extend proven services where possible and protect existing behavior.

---

## 24. Relationship to accompanying resources

This specification should be used alongside:

- `rama_v5.md` — authoritative product and architecture plan.
- `RAMA_V5_BUILD_KIT.md` — engineering patterns, contract sketches and phase execution kit.
- `RAMA_V5_INTEGRATION_ACCEPTANCE_FRAMEWORK.md` — lifecycle, evidence standards, acceptance gates and integration governance.
- `RAMA_V5_FUTURE_PHASE_PREPARATION_PACK.md` — cross-phase dependencies, fixtures and preparation plans.
- `RAMA_V5_PHASE_2_SOURCE_INTAKE_BROWSER_SECURITY_BLUEPRINT.md` — source lifecycle, intake, browser and security boundaries.
- Accepted Phase 1 ADRs and implementation contracts.
- Current repository reports and verified branch diffs.

If this document conflicts with the master plan, accepted ADRs or an accepted implementation contract, the higher-authority artifact prevails and this specification must be reconciled.

---

**End of document — Phase 3 preparation blueprint v0.1**
