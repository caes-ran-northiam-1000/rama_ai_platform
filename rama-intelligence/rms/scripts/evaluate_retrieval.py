#!/usr/bin/env python3
"""Run a labeled retrieval benchmark against a live Rama API."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evaluation import evaluate_rankings  # noqa: E402


def load_cases(path: Path) -> list[dict]:
    raw = path.read_text("utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        cases = data if isinstance(data, list) else data.get("cases", [])
    else:
        cases = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if not isinstance(cases, list) or not cases:
        raise ValueError("The dataset must contain at least one evaluation case.")
    for index, case in enumerate(cases, 1):
        if not isinstance(case, dict) or not str(case.get("query") or "").strip():
            raise ValueError(f"Case {index} must contain a non-empty query.")
        ids = case.get("relevant_document_ids", [])
        if not isinstance(ids, list):
            raise ValueError(f"Case {index}: relevant_document_ids must be a list.")
    return cases


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="JSONL/NDJSON or JSON dataset")
    parser.add_argument("--url", default=os.getenv("RAMA_BACKEND_URL", "http://127.0.0.1:8798"))
    parser.add_argument("--username", default=os.getenv("RAMA_EVAL_USERNAME", "admin"))
    parser.add_argument("--password", default=os.getenv("RAMA_EVAL_PASSWORD"))
    parser.add_argument("--collection-id", default=None)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--candidate-k", type=int, default=100)
    parser.add_argument("--diversity", type=float, default=0.12)
    parser.add_argument("--output", type=Path, default=Path("rama-evaluation-report.json"))
    args = parser.parse_args()

    if not args.dataset.is_file():
        parser.error(f"Dataset not found: {args.dataset}")
    if args.top_k < 1 or args.candidate_k < args.top_k or not 0 <= args.diversity <= 1:
        parser.error("Require top-k >= 1, candidate-k >= top-k, and diversity between 0 and 1.")

    password = args.password or getpass.getpass("Rama password: ")
    cases = load_cases(args.dataset)
    session = requests.Session()
    session.headers.update({"Accept": "application/json", "User-Agent": "RamaRAGEval/4.0"})
    response = session.post(args.url.rstrip("/") + "/api/auth/login",
                            json={"username": args.username, "password": password, "remember": False}, timeout=30)
    response.raise_for_status()
    csrf = response.json().get("csrf_token")
    if not csrf:
        raise RuntimeError("Login response did not contain a CSRF token.")
    session.headers["X-CSRF-Token"] = csrf

    def search(query: str) -> list[dict]:
        response = session.post(args.url.rstrip("/") + "/api/knowledge/search", json={
            "query": query,
            "collection_ids": [args.collection_id] if args.collection_id else None,
            "limit": args.top_k,
            "candidate_k": args.candidate_k,
            "diversity": args.diversity,
        }, timeout=120)
        response.raise_for_status()
        return response.json().get("results", [])

    report = evaluate_rankings(cases, search, k_values=(1, 3, 5, 10, args.top_k))
    report["configuration"] = {
        "url": args.url, "collection_id": args.collection_id,
        "top_k": args.top_k, "candidate_k": args.candidate_k,
        "diversity": args.diversity, "dataset": str(args.dataset.resolve()),
    }
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), "utf-8")
    print(json.dumps(report["metrics"], indent=2))
    print(f"\nReport written to: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
