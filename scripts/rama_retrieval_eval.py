#!/usr/bin/env python3
"""Run a local retrieval benchmark and report precision, recall, MRR, and empty-query behavior.

Case file format:
{"name":"photosynthesis","query":"...","relevant":["record-id", "distinctive text"],"expect_empty":false}
At least one of relevant or expect_empty should be supplied per case.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path


def norm(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").casefold()).strip()


def match(record: dict, relevant: list[str]) -> bool:
    hay = {str(record.get(key) or "") for key in
           ("record_id", "chunk_id", "document_id", "document_name")}
    text = norm(" ".join(str(record.get(key) or "") for key in
                         ("title", "question", "text", "document_name")))
    return any(target in hay or (len(target) >= 12 and norm(target) in text)
               for target in relevant)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--backend", default=os.environ.get("RAMA_BACKEND_URL", "http://127.0.0.1:8798"))
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    if not args.backend.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]")):
        raise RuntimeError("Local evaluation uses the localhost dev-login endpoint.")
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("Case file must be a non-empty JSON array.")
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    base = args.backend.rstrip("/")

    def request(path: str, payload: dict | None = None, csrf: str = ""):
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            headers.update({"Content-Type": "application/json", "X-CSRF-Token": csrf})
        req = urllib.request.Request(base + path, data=data, headers=headers)
        try:
            with opener.open(req, timeout=args.timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise RuntimeError(f"{path} returned HTTP {exc.code}: {detail}") from exc

    login = request("/api/auth/dev-login", {})
    csrf = str(login.get("csrf_token") or "")
    catalog = request("/api/knowledge/collections")
    collection_ids = [str(c["collection_id"]) for c in catalog if c.get("collection_id")]
    if not collection_ids:
        raise RuntimeError("No visible collections found.")

    totals = {"precision": 0.0, "recall": 0.0, "mrr": 0.0, "empty_precision": 0.0}
    positive, negative = 0, 0
    failures = []
    for case in cases:
        query = str(case["query"])
        relevant = [str(x) for x in case.get("relevant", [])]
        expect_empty = bool(case.get("expect_empty", False))
        if not relevant and not expect_empty:
            raise ValueError(f"Case {case.get('name', query)!r} needs relevant targets or expect_empty=true")
        result = request("/api/knowledge/search", {
            "query": query, "collection_ids": case.get("collection_ids") or collection_ids,
            "limit": args.k, "kind": case.get("kind")}, csrf=csrf)
        rows = (result.get("results") or [])[:args.k]
        if expect_empty:
            negative += 1
            empty_precision = 1.0 if not rows else 0.0
            totals["empty_precision"] += empty_precision
            if rows:
                failures.append(f"{case.get('name', query)}: expected no hits, got {len(rows)}")
            print(f"{'PASS' if not rows else 'FAIL'} {case.get('name', query)}: {len(rows)} results; expected empty")
            continue
        positive += 1
        hits = [match(row, relevant) for row in rows]
        first = next((i + 1 for i, hit in enumerate(hits) if hit), None)
        precision = sum(hits) / args.k
        recall = min(1.0, sum(hits) / max(1, len(relevant)))
        mrr = 1 / first if first else 0.0
        totals["precision"] += precision
        totals["recall"] += recall
        totals["mrr"] += mrr
        if not first:
            failures.append(f"{case.get('name', query)}: relevant target not found in top {args.k}")
        print(f"{'PASS' if first else 'FAIL'} {case.get('name', query)}: P@{args.k}={precision:.2f}, R@{args.k}={recall:.2f}, MRR={mrr:.2f}")

    summary = {key: round(totals[key] / count, 4) if count else None
               for key, count in (("precision", positive), ("recall", positive),
                                  ("mrr", positive), ("empty_precision", negative))}
    print(json.dumps({"cases": len(cases), "positive_cases": positive,
                      "irrelevant_cases": negative, "metrics": summary,
                      "failures": failures}, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, urllib.error.URLError, RuntimeError, ValueError, KeyError) as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        raise SystemExit(2)
