# components/eval

V5 Evaluation page — retrieval/answer quality metrics and benchmarks.

- `EvalPage.tsx` — KPI cards, metric charts (Recharts), benchmark runs,
  saved-run history, run detail dialogs, system monitor card.
  Wired to `/api/eval/*` and `/api/v3/eval/*` via `ramaAdapter`.
  Retrieval metrics use `precision@k` / `ndcg@k` keys.
