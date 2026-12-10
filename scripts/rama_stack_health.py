#!/usr/bin/env python3
"""One-shot readiness check for the canonical Rama daemon, backend and frontend."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rama-engine"))


def get_json(url: str, timeout: float) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            code, body = response.status, response.read()
    except urllib.error.HTTPError as exc:
        code, body = exc.code, exc.read()
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        payload = {"body_preview": body[:200].decode("utf-8", "replace")}
    return code, payload if isinstance(payload, dict) else {"body": payload}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print machine-readable status")
    parser.add_argument("--timeout", type=float, default=4.0)
    args = parser.parse_args()

    backend = os.environ.get("RAMA_BACKEND_URL", "http://127.0.0.1:8798").rstrip("/")
    frontend = os.environ.get("RAMA_FRONTEND_URL", "http://127.0.0.1:5173").rstrip("/")
    vision = os.environ.get("RAMA_VISION_URL", "http://127.0.0.1:8080").rstrip("/")
    report: dict[str, dict] = {}

    try:
        code, data = get_json(f"{backend}/api/ready", args.timeout)
        report["backend"] = {"ok": code == 200 and data.get("ready") is True,
                             "url": f"{backend}/api/ready", "status_code": code,
                             "status": data.get("status"), "checks": data.get("checks", {})}
    except Exception as exc:
        report["backend"] = {"ok": False, "url": f"{backend}/api/ready", "error": str(exc)}

    try:
        request = urllib.request.Request(frontend, headers={"Accept": "text/html"})
        with urllib.request.urlopen(request, timeout=args.timeout) as response:
            report["frontend"] = {"ok": 200 <= response.status < 400,
                                  "url": frontend, "status_code": response.status}
    except Exception as exc:
        report["frontend"] = {"ok": False, "url": frontend, "error": str(exc)}

    try:
        code, data = get_json(f"{vision}/health", args.timeout)
        report["vision"] = {"ok": code == 200 and data.get("status") == "ok",
                             "url": f"{vision}/health", "status_code": code,
                             "status": data.get("status")}
    except Exception as exc:
        report["vision"] = {"ok": False, "url": f"{vision}/health", "error": str(exc)}

    try:
        from rama_slm import runtime_daemon
        daemon = runtime_daemon.call({"cmd": "status"}, root=ROOT, timeout=args.timeout)
        report["daemon"] = {"ok": daemon.get("status") == "ready", "status": daemon.get("status"),
                            "error": daemon.get("error") or daemon.get("last_error")}
        report["model"] = {"ok": daemon.get("model_state") == "ready" and daemon.get("runtime_present") is True,
                           "status": daemon.get("model_state"),
                           "runtime_present": daemon.get("runtime_present"),
                           "slots": daemon.get("slots", [])}
    except Exception as exc:
        report["daemon"] = {"ok": False, "error": str(exc)}
        report["model"] = {"ok": False, "error": "daemon unavailable"}

    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        for name in ("daemon", "model", "backend", "frontend", "vision"):
            item = report[name]
            state = "READY" if item.get("ok") else "DOWN"
            detail = item.get("model_state") or item.get("status") or item.get("url") or item.get("error", "")
            print(f"{name:8} {state:5} {detail}")
        for name, item in report.get("backend", {}).get("checks", {}).items():
            print(f"  {name:22} {'ok' if item.get('ok') else 'degraded'}")
    return 0 if all(item.get("ok") for item in report.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
