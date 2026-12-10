#!/usr/bin/env python3
"""Repeatable local login, chat streaming, retrieval, and citation acceptance check."""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request


class LocalClient:
    def __init__(self, base: str, timeout: float):
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        self.csrf: str | None = None

    def request(self, path: str, payload: dict | None = None) -> tuple[object, dict]:
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
            if self.csrf:
                headers["X-CSRF-Token"] = self.csrf
        req = urllib.request.Request(self.base + path, data=data, headers=headers)
        with self.opener.open(req, timeout=self.timeout) as response:
            raw = response.read()
        return json.loads(raw), headers

    def stream(self, path: str, payload: dict) -> tuple[str, dict]:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream",
                   "X-CSRF-Token": self.csrf or ""}
        req = urllib.request.Request(self.base + path, data=json.dumps(payload).encode(),
                                     headers=headers)
        events = []
        with self.opener.open(req, timeout=self.timeout) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("data:"):
                    try:
                        events.append(json.loads(line[5:].strip()))
                    except ValueError:
                        pass
        done = next((event for event in reversed(events) if event.get("type") == "done"), {})
        if not done or done.get("error"):
            raise RuntimeError(f"Chat stream failed: {done.get('error', 'missing done event')}")
        answer = str(done.get("answer") or "")
        return answer, {"events": events, "done": done}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", default=os.environ.get("RAMA_BACKEND_URL", "http://127.0.0.1:8798"))
    parser.add_argument("--frontend", default=os.environ.get("RAMA_FRONTEND_URL", "http://127.0.0.1:5173"))
    parser.add_argument("--query", default="What is photosynthesis and what role does chlorophyll play?")
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    if not args.backend.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]")):
        raise RuntimeError("Dev-login acceptance check only permits a localhost backend.")
    with urllib.request.urlopen(args.frontend, timeout=10) as response:
        if response.status >= 400:
            raise RuntimeError("Frontend is not reachable.")
    print("PASS frontend reachable", flush=True)

    client = LocalClient(args.backend, args.timeout)
    login, _ = client.request("/api/auth/dev-login", {})
    client.csrf = str(login.get("csrf_token") or "")
    if not client.csrf:
        raise RuntimeError("Dev login did not return a CSRF token.")
    me, _ = client.request("/api/auth/me")
    if not me.get("user"):
        raise RuntimeError("Session did not persist after dev login.")
    print("PASS dev login and session", flush=True)

    collections, _ = client.request("/api/knowledge/collections")
    ids = [str(row["collection_id"]) for row in collections if row.get("collection_id")]
    if not ids:
        raise RuntimeError("No visible collections found.")
    search, _ = client.request("/api/knowledge/search", {
        "query": args.query, "collection_ids": ids, "limit": 5})
    results = search.get("results") or []
    if not results:
        raise RuntimeError("Expected an in-domain retrieval result, got none.")
    print(f"PASS retrieval ({len(results)} results)", flush=True)

    answer, stream = client.stream("/api/chat/stream", {
        "question": "In one or two sentences, explain photosynthesis and chlorophyll.",
        "use_knowledge": True, "collection_ids": ids, "depth": "brief", "save": False,
        "generation": {"max_new_tokens": 160}})
    done = stream["done"]
    if not answer.strip():
        raise RuntimeError("Chat stream returned an empty answer.")
    cited = set(done.get("citations") or [])
    if not cited or not cited.issubset({str(r.get("cite_id")) for r in results} | {
            str(r.get("cite_id")) for e in stream["events"] if e.get("type") == "sources"
            for r in e.get("records", [])}):
        raise RuntimeError("Chat returned no valid citation to its retrieved sources.")
    if not any(event.get("type") in {"token", "replace"} for event in stream["events"]):
        raise RuntimeError("Chat completed without streaming answer text.")
    print(f"PASS chat streaming and citations ({len(cited)} cited)", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, urllib.error.URLError, RuntimeError, ValueError, KeyError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        raise SystemExit(1)
