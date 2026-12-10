# Sydney quality gates

Sydney must not rely on a single automated score to declare an answer correct.
It must combine retrieval diagnostics, citation integrity, human review, and
operational health.

## Release gates

| Gate | Requirement | Blocking? |
|---|---|---|
| Unit tests | All new and relevant existing tests pass | Yes |
| Authorization matrix | Cross-user and privilege tests pass | Yes |
| Retrieval evaluation | No meaningful regression in recall@k or MRR | Yes |
| Citation integrity | No accepted citation to an unsupplied source ID | Yes |
| Prompt-injection tests | Document instructions cannot trigger unauthorized actions | Yes |
| Upload safety | Malicious, oversized, empty, and malformed files are rejected safely | Yes |
| Job durability | Jobs survive restart and duplicate submission | Yes |
| Accessibility | Keyboard, focus, labels, and live-region checks pass | Yes for UI release |
| Human review | Representative answers reviewed against gold labels | Yes for quality claims |
| Performance | Chat latency remains within agreed budget | Yes |
| Rollback | Feature can be disabled without data loss or broken UI | Yes |

## Evaluation datasets

Maintain separate datasets:

1. `golden_retrieval.jsonl` — query plus relevant source IDs.
2. `golden_answers.jsonl` — query, expected evidence, and human-reviewed answer.
3. `adversarial_documents.jsonl` — prompt-injection and unsafe-content cases.
4. `document_parsing.jsonl` — PDF, DOCX, EPUB, Markdown, TXT, CSV, and JSON cases.
5. `treaty_analysis.jsonl` — public-domain treaties and expected analytical elements.
6. `export_regression.jsonl` — chat and project export cases.

## Human review rubric

For each answer, reviewers score:

- Factual support
- Source relevance
- Citation integrity
- Completeness
- Clarity
- Uncertainty disclosure
- Conflict handling
- Safety
- Usefulness

A response may be useful without being perfect, but it must never present
unsupported claims as sourced facts.

## Continuous evaluation

Run retrieval evaluation on:

- Every retrieval change.
- Every embedding-model change.
- Every chunking change.
- Every prompt change.
- Every model change.
- Every Sydney release candidate.

Run full answer evaluation on a scheduled basis and before major releases.
