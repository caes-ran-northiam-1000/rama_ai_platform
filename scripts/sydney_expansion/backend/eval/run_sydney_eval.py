#!/usr/bin/env python3
"""Run Sydney retrieval evaluation against a JSONL gold set.

Usage:
    python run_sydney_eval.py --cases eval/sydney_golden_qa.jsonl --k 5

Each input row should look like:

    {"query": "What is Brahman?", "relevant_ids": ["know_001", "know_002"]}

The script reports recall@k, precision@k, and MRR. These are retrieval
diagnostics, not proof of answer correctness.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from sydney_eval import EvalCase, evaluate_retrieval, load_cases


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", required=True)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    cases = load_cases(args.cases)

    # TODO: Replace with the configured SydneyRagService retrieval callable.
    def retrieve(query: str, top_k: int):
        raise NotImplementedError("Connect SydneyRagService.retrieve")

    metrics = evaluate_retrieval(cases, retrieve, k=args.k)
    payload = {
        "k": args.k,
        "metrics": metrics.as_dict(),
        "note": "Retrieval diagnostics; human review is required for correctness.",
    }
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
