# Rama knowledge collections

This catalog describes the canonical file-backed knowledge store. Names are
friendly labels exposed by the API; collection IDs remain stable for internal
selection. Counts are derived at runtime from `records.jsonl`, `lineage.jsonl`,
and `chunks.jsonl`.

| Collection | Contents |
| --- | --- |
| Rama Knowledge Library | Indexed Rama Q&A and reference knowledge, including the `master_qnas_de_rama.jsonl` corpus. |
| Feedback Corpus | Feedback records used to inform responses and quality review. |
| Trusted Feedback | Curated feedback records approved for trusted retrieval. |

Collection names, descriptions, document counts, and chunk counts appear in the
chat context selector and `/api/knowledge/collections`. The counts reflect
indexed source URIs and canonical chunks; a record may represent an entry in a
larger source file.

## Retrieval quality checks

The repeatable local benchmark lives in
[`retrieval-eval-cases.json`](retrieval-eval-cases.json). It includes two
positive photosynthesis cases with known record IDs and one irrelevant query
that should return no results. Run it from the repository root:

```bash
rama-platform/.venv/bin/python scripts/rama_retrieval_eval.py docs/retrieval-eval-cases.json
```

Add representative questions with relevant record IDs (or distinctive text
snippets) as the corpus evolves. Positive cases report precision@k, recall@k,
and MRR; irrelevant cases fail if retrieval returns any records.
