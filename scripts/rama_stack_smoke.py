#!/usr/bin/env python3
"""Exercise the live Rama UI/API and model; optional API key tests chat end to end."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rama-engine"))


def request_json(url: str, payload: dict | None = None, headers: dict | None = None,
                 timeout: float = 120) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read())
    if not isinstance(result, dict):
        raise RuntimeError(f"Expected an object from {url}")
    return result


def request_sse(url: str, payload: dict, timeout: float) -> str:
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
    parts: list[str] = []
    with urllib.request.urlopen(request, timeout=timeout) as response:
        for raw in response:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            try:
                event = json.loads(line[5:].strip())
            except ValueError:
                continue
            if event.get("type") in {"token", "replace"}:
                parts.append(str(event.get("text") or ""))
            elif event.get("type") == "done" and event.get("answer"):
                parts = [str(event["answer"])]
            elif event.get("type") == "error":
                raise RuntimeError(str(event.get("error") or "Chat request failed"))
    return "".join(parts).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", default="Reply with a short greeting.")
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    backend = os.environ.get("RAMA_BACKEND_URL", "http://127.0.0.1:8798").rstrip("/")
    frontend = os.environ.get("RAMA_FRONTEND_URL", "http://127.0.0.1:5173").rstrip("/")

    with urllib.request.urlopen(frontend, timeout=8) as response:
        if response.status >= 400:
            raise RuntimeError(f"Frontend returned HTTP {response.status}")
    ready = request_json(f"{backend}/api/ready", timeout=8)
    if not ready.get("ready"):
        raise RuntimeError("Backend is not ready: " + json.dumps(ready.get("checks", {})))
    print("Frontend and backend readiness: OK")

    api_key = os.environ.get("RAMA_SMOKE_API_KEY")
    if api_key:
        start = time.monotonic()
        reply = request_json(
            f"{backend}/v1/chat/completions",
            {"model": "rama", "messages": [{"role": "user", "content": args.prompt}],
             "stream": False, "max_tokens": 48,
             "rama": {"use_knowledge": False}},
            {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=args.timeout)
        text = str(reply.get("choices", [{}])[0].get("message", {}).get("content", "")).strip()
        route = "authenticated backend chat API"
        elapsed = time.monotonic() - start
    elif os.environ.get("RAMA_SMOKE_GUEST_CHAT") == "1":
        start = time.monotonic()
        text = request_sse(
            f"{frontend}/api/chat/stream",
            {"question": args.prompt, "use_knowledge": False, "depth": "brief",
             "generation": {"max_new_tokens": 48}, "save": False},
            timeout=args.timeout)
        route = "frontend proxy /api/chat/stream (temporary guest access)"
        elapsed = time.monotonic() - start
    else:
        from rama_slm import runtime_daemon
        start = time.monotonic()
        reply = runtime_daemon.call(
            {"cmd": "generate", "prompt": args.prompt,
             "config": {"max_new_tokens": 48}}, root=ROOT, timeout=args.timeout)
        text = str(reply.get("text", "")).strip()
        route = "runtime model (set RAMA_SMOKE_API_KEY to include authenticated backend chat)"
        elapsed = time.monotonic() - start
        if reply.get("error"):
            raise RuntimeError(f"Model generation failed: {reply['error']}")

    if not text:
        raise RuntimeError("Model returned an empty response")
    print(f"{route}: OK ({elapsed:.1f}s)")
    print("Response: " + " ".join(text.split())[:300])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Smoke check failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
