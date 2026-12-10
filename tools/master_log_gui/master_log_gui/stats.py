"""Small statistics helpers (pure Python)."""

from __future__ import annotations

import re
import time
from collections import defaultdict, deque
from typing import Iterable

from .client import LogRow


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


class RateTracker:
    """Counts events in 1-second buckets for sparklines."""

    def __init__(self, horizon: int = 120):
        self._b: deque[list[float]] = deque(maxlen=horizon)  # [second, count]

    def push(self, n: int = 1, now: float | None = None) -> None:
        sec = int(time.time() if now is None else now)
        if self._b and self._b[-1][0] == sec:
            self._b[-1][1] += n
        else:
            self._b.append([sec, n])

    def series(self, n: int = 60, now: float | None = None) -> list[int]:
        end = int(time.time() if now is None else now)
        lookup = {int(s): c for s, c in self._b}
        return [int(lookup.get(end - (n - 1 - i), 0)) for i in range(n)]


def summarize(rows: Iterable[LogRow]) -> dict:
    n = errors = warns = 0
    lats: list[float] = []
    for r in rows:
        n += 1
        if r.level == "error":
            errors += 1
        elif r.level == "warning":
            warns += 1
        if r.latency_ms is not None:
            lats.append(r.latency_ms)
    return {
        "count": n, "errors": errors, "warnings": warns,
        "err_pct": (100.0 * (errors + warns) / n) if n else 0.0,
        "p50": percentile(lats, 50), "p95": percentile(lats, 95),
        "p99": percentile(lats, 99), "max": max(lats) if lats else None,
    }


_ID_SEG = re.compile(r"^(?:\d+|[0-9a-f]{8,}(?:-[0-9a-f]{4,})*)$", re.I)


def endpoint_key(r: LogRow) -> str:
    method, target = r.display
    target = target.split("?", 1)[0]
    if r.path or target.startswith("/"):
        target = "/".join(":id" if _ID_SEG.match(seg) else seg for seg in target.split("/"))
    label = f"{method} {target}".strip()
    return label if (r.path or target.startswith("/")) else f"[{r.category}] {label}"


def filter_token(r: LogRow) -> str:
    """A query-language term that selects (roughly) this row's endpoint group."""
    method, target = r.display
    target = target.split("?", 1)[0]
    if r.path or target.startswith("/"):
        keep = []
        for seg in target.split("/"):
            if _ID_SEG.match(seg):
                keep.append("")
                break
            keep.append(seg)
        prefix = "/".join(keep)
        tok = f'path:"{prefix}"' if " " in prefix else f"path:{prefix}"
        return f"{tok} method:{method}" if method else tok
    cat = f"cat:{r.category}" if r.category else ""
    return f'{cat} action:"{r.action}"'.strip()


def endpoint_table(rows: Iterable[LogRow]) -> list[dict]:
    groups: dict[str, list[LogRow]] = defaultdict(list)
    for r in rows:
        groups[endpoint_key(r)].append(r)
    out = []
    for key, rs in groups.items():
        lats = [r.latency_ms for r in rs if r.latency_ms is not None]
        bad = sum(1 for r in rs if r.level != "info")
        out.append({
            "key": key, "count": len(rs), "errors": bad,
            "err_pct": 100.0 * bad / len(rs),
            "p50": percentile(lats, 50), "p95": percentile(lats, 95),
            "max": max(lats) if lats else None,
            "category": rs[0].category, "token": filter_token(rs[0]),
        })
    out.sort(key=lambda d: (-d["count"], d["key"]))
    return out


def category_counts(rows: Iterable[LogRow]) -> list[tuple[str, int]]:
    c: dict[str, int] = defaultdict(int)
    for r in rows:
        c[r.category or "—"] += 1
    return sorted(c.items(), key=lambda kv: -kv[1])


def fmt_ms(v: float | None) -> str:
    if v is None:
        return "—"
    if v >= 1000:
        return f"{v / 1000:.2f} s"
    if v < 10:
        return f"{v:.1f} ms"
    return f"{v:.0f} ms"


# -- error clustering -----------------------------------------------------------
_DIGITS = re.compile(r"\d+")
_WS = re.compile(r"\s+")


def error_signature(r: LogRow) -> str:
    """Stable grouping key for one failure: category + status class + message template."""
    msg = ""
    m = r.meta or {}
    for k in ("error", "exception", "message", "reason", "err"):
        v = m.get(k)
        if isinstance(v, str) and v:
            msg = v
            break
        if isinstance(v, dict):
            msg = str(v.get("message") or v.get("type") or "")
            if msg:
                break
    if not msg:
        msg = r.detail or r.action or ""
    msg = _DIGITS.sub("#", msg)
    msg = _WS.sub(" ", msg).strip()
    if len(msg) > 90:
        msg = msg[:87] + "…"
    cls = f"{r.status // 100}xx" if r.status is not None else (r.level or "?")
    return f"{r.category or '-'} · {cls} · {msg or '(no message)'}"


def error_clusters(rows: Iterable[LogRow], limit: int = 50) -> list[dict]:
    """Group non-info rows by signature -> [{signature, count, last_ts, sample}]."""
    groups: dict[str, dict] = {}
    for r in rows:
        if r.level == "info":
            continue
        sig = error_signature(r)
        g = groups.get(sig)
        if g is None:
            g = groups[sig] = {"signature": sig, "count": 0, "last_ts": 0.0, "sample": r}
        g["count"] += 1
        if r.ts > g["last_ts"]:
            g["last_ts"] = r.ts
    out = sorted(groups.values(), key=lambda g: -g["count"])
    return out[:limit]


# -- time-window comparison -------------------------------------------------------
def in_window(r: LogRow, t0: float, t1: float) -> bool:
    return bool(r.ts) and t0 <= r.ts < t1


def window_stats(rows: Iterable[LogRow], t0: float, t1: float) -> dict:
    """summarize() restricted to [t0, t1) plus the matching endpoint table."""
    rs = [r for r in rows if in_window(r, t0, t1)]
    s = summarize(rs)
    s["endpoints"] = endpoint_table(rs)
    return s


def diff_windows(rows_a: list[LogRow], rows_b: list[LogRow]) -> dict:
    """Compare two windows: scalar deltas + endpoints that changed most."""
    sa, sb = summarize(rows_a), summarize(rows_b)
    keys = ("count", "errors", "err_pct", "p50", "p95", "p99", "max")
    delta = {k: (sa[k] - sb[k]) if isinstance(sa[k], (int, float)) and isinstance(sb[k], (int, float)) else None
             for k in keys}
    ea = {d["key"]: d for d in endpoint_table(rows_a)}
    eb = {d["key"]: d for d in endpoint_table(rows_b)}
    movers = []
    for key in set(ea) | set(eb):
        a, b = ea.get(key, {}), eb.get(key, {})
        dc = (a.get("count") or 0) - (b.get("count") or 0)
        dp = (a.get("err_pct") or 0) - (b.get("err_pct") or 0)
        if abs(dc) >= 3 or abs(dp) >= 10:
            movers.append({"key": key, "a": a, "b": b, "dcount": dc, "derr": dp})
    movers.sort(key=lambda m: (-abs(m["dcount"]), -abs(m["derr"])))
    return {"a": sa, "b": sb, "delta": delta, "movers": movers[:25]}


# -- latency histogram ------------------------------------------------------------
HIST_BINS = (0, 50, 100, 200, 500, 1000, 2000, 5000, 10000, float("inf"))


def latency_histogram(rows: Iterable[LogRow], bins=HIST_BINS) -> list[tuple[str, int]]:
    """Count rows with latency in each [lo, hi) bucket -> [(label, n)]."""
    counts = [0] * (len(bins) - 1)
    total = 0
    for r in rows:
        if r.latency_ms is None:
            continue
        total += 1
        v = r.latency_ms
        for i in range(len(bins) - 1):
            if bins[i] <= v < bins[i + 1]:
                counts[i] += 1
                break
    labels = []
    for i in range(len(bins) - 1):
        lo, hi = bins[i], bins[i + 1]
        labels.append(f"{fmt_ms(lo) if lo else '0'}–{fmt_ms(hi) if hi != float('inf') else '∞'}")
    return list(zip(labels, counts))
