#!/usr/bin/env python3
"""perf_smoke.py — lightweight performance smoke test for the Rama platform.

Stdlib only (urllib, concurrent.futures, statistics). Read-only GET requests
against a local-first FastAPI backend; never sends mutations unless
``--allow-writes`` is passed AND a non-GET method is explicitly requested.

Modes:
  latency     N sequential requests per endpoint -> p50/p95/p99, error rate, rps
  concurrency C workers x M requests per endpoint -> throughput, errors, latency
  soak        duration-based polling -> latency drift over time

Usage:
  /opt/anaconda3/bin/python3 scripts/perf_smoke.py latency \
      --base-url http://127.0.0.1:8798 --requests 50
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.cookiejar import MozillaCookieJar
from pathlib import Path

DEFAULT_ENDPOINTS = [
    "/api/health",
    "/api/sydney/health",
    "/api/sydney/metrics",
]

DEFAULT_TIMEOUT = 10.0


def parse_endpoint(spec: str) -> tuple[str, str]:
    """Parse 'GET /api/x' or bare '/api/x' into (method, path)."""
    parts = spec.strip().split(None, 1)
    if len(parts) == 2 and parts[0].upper() in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}:
        return parts[0].upper(), parts[1].strip()
    return "GET", spec.strip()


def load_cookies(cookie_file: str | None) -> MozillaCookieJar | None:
    if not cookie_file:
        return None
    jar = MozillaCookieJar(cookie_file)
    jar.load(ignore_discard=True, ignore_expires=True)
    return jar


def make_opener(cookie_jar: MozillaCookieJar | None):
    handlers = []
    if cookie_jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(cookie_jar))
    return urllib.request.build_opener(*handlers)


def one_request(opener, url: str, method: str, headers: dict, timeout: float) -> dict:
    """Single request. Returns {ok, status, latency_ms, error}."""
    req = urllib.request.Request(url, method=method, headers=headers)
    t0 = time.perf_counter()
    try:
        with opener.open(req, timeout=timeout) as resp:
            resp.read()  # drain body
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            exc.read()
        except Exception:
            pass
    except Exception as exc:  # URLError, timeout, connection refused, ...
        return {
            "ok": False,
            "status": None,
            "latency_ms": (time.perf_counter() - t0) * 1000.0,
            "error": f"{type(exc).__name__}: {exc}",
        }
    latency_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "ok": 200 <= status < 300,
        "status": status,
        "latency_ms": latency_ms,
        "error": None if 200 <= status < 300 else f"HTTP {status}",
    }


def percentile(sorted_values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile on a sorted list."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = max(1, min(len(sorted_values), int(round((pct / 100.0) * len(sorted_values)))))
    return sorted_values[rank - 1]


def latency_stats(samples: list[float]) -> dict:
    s = sorted(samples)
    return {
        "count": len(s),
        "min_ms": round(s[0], 2) if s else None,
        "p50_ms": round(percentile(s, 50), 2) if s else None,
        "p95_ms": round(percentile(s, 95), 2) if s else None,
        "p99_ms": round(percentile(s, 99), 2) if s else None,
        "max_ms": round(s[-1], 2) if s else None,
        "mean_ms": round(statistics.fmean(s), 2) if s else None,
        "stdev_ms": round(statistics.stdev(s), 2) if len(s) > 1 else 0.0,
    }


def join_url(base: str, path: str) -> str:
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return base.rstrip("/") + "/" + path.lstrip("/")


def measure_one(opener, url, method, headers, timeout, n):
    samples, errors = [], []
    t0 = time.perf_counter()
    for _ in range(n):
        r = one_request(opener, url, method, headers, timeout)
        samples.append(r["latency_ms"])
        if not r["ok"]:
            errors.append(r)
    wall = time.perf_counter() - t0
    return {
        "samples": samples,
        "errors": errors,
        "wall_s": wall,
        "error_rate": len(errors) / n if n else 0.0,
        "rps": n / wall if wall > 0 else 0.0,
    }


def cmd_latency(args, opener, headers):
    out = []
    for spec in args.endpoints:
        method, path = parse_endpoint(spec)
        if method != "GET" and not args.allow_writes:
            print(f"SKIP {method} {path} (non-GET requires --allow-writes)", file=sys.stderr)
            continue
        url = join_url(args.base_url, path)
        m = measure_one(opener, url, method, headers, args.timeout, args.requests)
        stats = latency_stats(m["samples"])
        stats.update({
            "endpoint": path,
            "method": method,
            "url": url,
            "error_rate": round(m["error_rate"], 4),
            "errors": len(m["errors"]),
            "rps": round(m["rps"], 2),
            "wall_s": round(m["wall_s"], 3),
            "error_samples": [e["error"] for e in m["errors"][:5]],
        })
        out.append(stats)
    return out


def cmd_concurrency(args, opener, headers):
    out = []
    for spec in args.endpoints:
        method, path = parse_endpoint(spec)
        if method != "GET" and not args.allow_writes:
            print(f"SKIP {method} {path} (non-GET requires --allow-writes)", file=sys.stderr)
            continue
        url = join_url(args.base_url, path)
        total = args.workers * args.requests
        samples, errors = [], []
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [
                pool.submit(one_request, opener, url, method, headers, args.timeout)
                for _ in range(total)
            ]
            for fut in as_completed(futures):
                r = fut.result()
                samples.append(r["latency_ms"])
                if not r["ok"]:
                    errors.append(r)
        wall = time.perf_counter() - t0
        stats = latency_stats(samples)
        stats.update({
            "endpoint": path,
            "method": method,
            "url": url,
            "workers": args.workers,
            "requests_per_worker": args.requests,
            "total_requests": total,
            "error_rate": round(len(errors) / total, 4) if total else 0.0,
            "errors": len(errors),
            "rps": round(total / wall, 2) if wall > 0 else 0.0,
            "wall_s": round(wall, 3),
            "error_samples": [e["error"] for e in errors[:5]],
        })
        out.append(stats)
    return out


def cmd_soak(args, opener, headers):
    out = []
    for spec in args.endpoints:
        method, path = parse_endpoint(spec)
        if method != "GET" and not args.allow_writes:
            print(f"SKIP {method} {path} (non-GET requires --allow-writes)", file=sys.stderr)
            continue
        url = join_url(args.base_url, path)
        deadline = time.perf_counter() + args.duration
        samples, errors = [], []
        windows = []  # (elapsed_s, window_mean_ms, window_errors)
        window_start = time.perf_counter()
        window_samples, window_errors = [], 0
        first_half, second_half = [], []
        while time.perf_counter() < deadline:
            r = one_request(opener, url, method, headers, args.timeout)
            samples.append(r["latency_ms"])
            if not r["ok"]:
                errors.append(r)
            window_samples.append(r["latency_ms"])
            if not r["ok"]:
                window_errors += 1
            now = time.perf_counter()
            if now - window_start >= args.window:
                windows.append({
                    "t_s": round(now - (deadline - args.duration), 1),
                    "mean_ms": round(statistics.fmean(window_samples), 2),
                    "errors": window_errors,
                })
                window_start, window_samples, window_errors = now, [], 0
        # split halves for drift
        mid = len(samples) // 2
        first_half, second_half = samples[:mid], samples[mid:]
        drift_pct = None
        if first_half and second_half:
            drift_pct = round(
                (statistics.fmean(second_half) - statistics.fmean(first_half))
                / max(statistics.fmean(first_half), 1e-9) * 100.0, 2
            )
        stats = latency_stats(samples)
        stats.update({
            "endpoint": path,
            "method": method,
            "url": url,
            "duration_s": args.duration,
            "total_requests": len(samples),
            "error_rate": round(len(errors) / len(samples), 4) if samples else 0.0,
            "errors": len(errors),
            "first_half_mean_ms": round(statistics.fmean(first_half), 2) if first_half else None,
            "second_half_mean_ms": round(statistics.fmean(second_half), 2) if second_half else None,
            "latency_drift_pct": drift_pct,
            "windows": windows,
            "error_samples": [e["error"] for e in errors[:5]],
        })
        out.append(stats)
    return out


def print_table(mode: str, results: list[dict]):
    print(f"\n=== perf_smoke [{mode}] ===")
    if not results:
        print("(no endpoints measured)")
        return
    if mode == "soak":
        header = f"{'endpoint':<28} {'reqs':>6} {'err%':>6} {'p50':>8} {'p95':>8} {'drift%':>8} {'first':>8} {'second':>8}"
        print(header)
        print("-" * len(header))
        for r in results:
            print(f"{r['endpoint']:<28} {r['total_requests']:>6} {r['error_rate']*100:>5.1f}% "
                  f"{r['p50_ms'] or 0:>8.2f} {r['p95_ms'] or 0:>8.2f} "
                  f"{(r['latency_drift_pct'] if r['latency_drift_pct'] is not None else 0):>8.2f} "
                  f"{(r['first_half_mean_ms'] or 0):>8.2f} {(r['second_half_mean_ms'] or 0):>8.2f}")
        return
    if mode == "concurrency":
        header = f"{'endpoint':<28} {'workers':>7} {'reqs':>6} {'rps':>8} {'err%':>6} {'p50':>8} {'p95':>8} {'p99':>8} {'max':>8}"
        print(header)
        print("-" * len(header))
        for r in results:
            print(f"{r['endpoint']:<28} {r['workers']:>7} {r['total_requests']:>6} {r['rps']:>8.1f} "
                  f"{r['error_rate']*100:>5.1f}% {r['p50_ms'] or 0:>8.2f} {r['p95_ms'] or 0:>8.2f} "
                  f"{r['p99_ms'] or 0:>8.2f} {r['max_ms'] or 0:>8.2f}")
        return
    # latency
    header = f"{'endpoint':<28} {'reqs':>6} {'rps':>8} {'err%':>6} {'p50':>8} {'p95':>8} {'p99':>8} {'max':>8} {'mean':>8}"
    print(header)
    print("-" * len(header))
    for r in results:
        print(f"{r['endpoint']:<28} {r['count']:>6} {r['rps']:>8.1f} "
              f"{r['error_rate']*100:>5.1f}% {r['p50_ms'] or 0:>8.2f} {r['p95_ms'] or 0:>8.2f} "
              f"{r['p99_ms'] or 0:>8.2f} {r['max_ms'] or 0:>8.2f} {r['mean_ms'] or 0:>8.2f}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="perf_smoke.py",
        description="Read-only performance smoke test for the Rama backend.",
    )
    p.add_argument("mode", choices=["latency", "concurrency", "soak"])
    p.add_argument("--base-url", default="http://127.0.0.1:8798")
    p.add_argument("--endpoint", action="append", dest="endpoints",
                   help="Endpoint spec 'PATH' or 'METHOD PATH' (repeatable). Default: health endpoints.")
    p.add_argument("--requests", type=int, default=20,
                   help="latency: requests per endpoint; concurrency: requests per worker")
    p.add_argument("--workers", type=int, default=8, help="concurrency: worker threads")
    p.add_argument("--duration", type=int, default=300, help="soak: seconds")
    p.add_argument("--window", type=float, default=30.0, help="soak: reporting window seconds")
    p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    p.add_argument("--cookie-file", help="Netscape-format cookie file (e.g. from curl -c)")
    p.add_argument("--cookie", action="append", default=[],
                   help="Raw 'name=value' cookie header (repeatable)")
    p.add_argument("--token", help="Bearer token sent as Authorization header")
    p.add_argument("--allow-writes", action="store_true",
                   help="Permit non-GET methods listed in --endpoint (default: GET only)")
    p.add_argument("--max-errors", type=float, default=0.0,
                   help="Exit non-zero if any endpoint error rate exceeds this fraction (default 0.0)")
    p.add_argument("--json", dest="json_path", help="Write full JSON results to this path")
    args = p.parse_args(argv)

    args.endpoints = args.endpoints or list(DEFAULT_ENDPOINTS)

    headers = {"User-Agent": "rama-perf-smoke/1.0", "Accept": "application/json"}
    if args.token:
        headers["Authorization"] = f"Bearer {args.token}"
    if args.cookie:
        headers["Cookie"] = "; ".join(c for c in args.cookie)

    jar = load_cookies(args.cookie_file)
    opener = make_opener(jar)

    if args.mode == "latency":
        results = cmd_latency(args, opener, headers)
    elif args.mode == "concurrency":
        results = cmd_concurrency(args, opener, headers)
    else:
        results = cmd_soak(args, opener, headers)

    print_table(args.mode, results)

    # print soak windows detail
    if args.mode == "soak":
        for r in results:
            print(f"\nwindows for {r['endpoint']}:")
            for w in r.get("windows", []):
                print(f"  t={w['t_s']:>7}s  mean={w['mean_ms']:>8.2f}ms  errors={w['errors']}")

    if args.json_path:
        Path(args.json_path).write_text(json.dumps({
            "mode": args.mode,
            "base_url": args.base_url,
            "timestamp": time.time(),
            "results": results,
        }, indent=2))
        print(f"\nJSON written to {args.json_path}")

    # breach check
    breached = [r for r in results if r.get("error_rate", 0.0) > args.max_errors]
    if breached:
        for r in breached:
            print(f"ERROR-RATE BREACH: {r['endpoint']} {r['error_rate']*100:.2f}% > {args.max_errors*100:.2f}%",
                  file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
