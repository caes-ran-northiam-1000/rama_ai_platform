"""Row serialisation: CSV / JSON / NDJSON / text lines / cURL (pure Python)."""

from __future__ import annotations

import csv
import io
import json
import shlex

from .client import LogRow

CSV_COLUMNS = ["ts", "time", "user", "via", "method", "path", "category", "action",
               "detail", "status", "latency_ms", "level", "meta"]


def to_csv(rows: list[LogRow]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for r in rows:
        w.writerow([r.ts, r.iso, r.who, r.via, r.display[0], r.path or r.display[1],
                    r.category, r.action, r.detail, r.status, r.latency_ms, r.level,
                    json.dumps(r.meta, ensure_ascii=False, default=str) if r.meta else ""])
    return buf.getvalue()


def to_json(rows: list[LogRow]) -> str:
    return json.dumps([r.to_dict() for r in rows], indent=2, ensure_ascii=False, default=str)


def to_ndjson(rows: list[LogRow]) -> str:
    return "\n".join(json.dumps(r.to_dict(), ensure_ascii=False, default=str) for r in rows) + "\n"


def format_line(r: LogRow) -> str:
    method, target = r.display
    parts = [r.hms + r.millis, f"[{r.category or '-'}]", method, target]
    if r.status is not None:
        parts.append(str(r.status))
    if r.latency_ms is not None:
        parts.append(f"{r.latency_ms:.0f}ms")
    if r.who:
        parts.append(f"@{r.who}")
    if r.detail:
        parts.append(f"— {r.detail}")
    return " ".join(p for p in parts if p)


def to_text(rows: list[LogRow]) -> str:
    return "\n".join(format_line(r) for r in rows)


def to_curl(r: LogRow, base_url: str) -> str | None:
    method, target = r.display
    if not (method and target.startswith("/")):
        return None
    cmd = ["curl", "-sS", "-X", method, "-H", "Accept: application/json", base_url.rstrip("/") + target]
    return " ".join(shlex.quote(c) for c in cmd)
