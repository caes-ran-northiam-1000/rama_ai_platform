"""Filter language for the log panes (pure Python, no Qt).

Terms are space separated and AND-ed together.

    free text            substring over action, detail, path, user, meta ...
    "two words"          quoted phrase
    /regex/              regular expression (when it contains regex symbols)
    field:value          see FIELDS below;  a,b = either;  -term or !term = NOT

Fields
    level:   error | warn | info                  (aliases: lvl)
    cat:     category, e.g. chat knowledge api     (aliases: category)
    status:  200  4xx  >=500  400..499            numeric, ranges, classes
    latency: >500  <=1.5s  100..900               ms unless a unit is given (lat, ms)
    age:     <5m  >1h                              how old the row is   (since:5m == age:<5m)
    method:  GET POST ...
    path:    substring of the request path
    user:    username or user id
    via:     browser | ...
    origin:  fe | be
    action: / detail: / meta:   substring of that field
    id:      row id, same numeric syntax as status
    is:      error warn info failed ok slow pinned fe be
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from .client import LogRow

SLOW_MS = 500.0

HELP_ROWS = [
    ("level:error,warn", "severity (error · warn · info)"),
    ("cat:knowledge", "category — knowledge = RAG, chat, api, auth, ui"),
    ("status:5xx", "also 404 · >=400 · 400..499"),
    ("latency:>500", "ms, or 1.5s · <200 · 100..900"),
    ("age:<5m", "newer than 5 minutes (s m h d)"),
    ("method:POST  path:/api/chat", "request fields"),
    ("user:ana  via:browser  origin:fe", "who / where it came from"),
    ("conn:staging  trace:abc123", "named connection · request trace id"),
    ("deep:/regex\\d+/", "regex over the whole row incl. meta"),
    ("is:failed  is:slow  is:pinned", "shortcuts (failed = status ≥ 400)"),
    ("-cat:auth  !is:ui", "prefix with - or ! to exclude"),
    ('"exact phrase"  /re\\d+/', "phrases and regular expressions"),
]


class Ctx:
    __slots__ = ("now", "pinned")

    def __init__(self, now: float | None = None, pinned=frozenset()):
        self.now = time.time() if now is None else now
        self.pinned = pinned


Pred = Callable[[LogRow, Ctx], bool]

_ALIASES = {
    "lvl": "level", "level": "level",
    "cat": "cat", "category": "cat", "c": "cat",
    "status": "status", "st": "status",
    "latency": "latency", "lat": "latency", "ms": "latency",
    "age": "age", "since": "since",
    "method": "method", "m": "method",
    "path": "path", "p": "path",
    "user": "user", "u": "user",
    "via": "via", "origin": "origin", "src": "origin",
    "action": "action", "detail": "detail", "meta": "meta", "id": "id", "is": "is",
    "conn": "conn", "connection": "conn", "cname": "conn",
    "trace": "trace", "tid": "trace",
    "deep": "deep",
}
_REGEX_META = set("^$[](){}|+*?\\.")
_DUR = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


@dataclass
class Query:
    raw: str = ""
    preds: list[Pred] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.preds

    def matches(self, row: LogRow, ctx: Ctx | None = None) -> bool:
        if not self.preds:
            return True
        ctx = ctx or Ctx()
        for p in self.preds:
            if not p(row, ctx):
                return False
        return True


# -- tokenizer -----------------------------------------------------------------
def tokenize(text: str) -> list[str]:
    """Whitespace split that keeps "quoted values" and /regex with spaces/ together."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        buf: list[str] = []
        quote = None
        in_re = False
        j = i
        while j < n:
            c = text[j]
            if quote:
                if c == quote:
                    quote = None
                else:
                    buf.append(c)
                j += 1
                continue
            if in_re:
                buf.append(c)
                if c == "/" and text[j - 1] != "\\":
                    in_re = False
                j += 1
                continue
            if c.isspace():
                break
            if c in "\"'":
                quote = c
                j += 1
                continue
            if c == "/" and (not buf or buf[-1] == ":" or buf in (["-"], ["!"])):
                in_re = True
            buf.append(c)
            j += 1
        out.append("".join(buf))
        i = max(j, i + 1)
    return out


# -- value parsers ---------------------------------------------------------------
def _duration(s: str, default_unit: str) -> float | None:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)?", s.strip().lower())
    if not m:
        return None
    return float(m.group(1)) * _DUR[m.group(2) or default_unit]


def _compare(op: str, a: float, b: float) -> bool:
    return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b, "=": a == b, "": a == b}[op]


def _numeric(value: str, get: Callable[[LogRow, Ctx], float | None],
             parse: Callable[[str], float | None], allow_class: bool = False) -> Pred:
    alts: list[Callable[[float], bool]] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if allow_class and re.fullmatch(r"[1-5]xx", part.lower()):
            lo = int(part[0]) * 100
            alts.append(lambda v, lo=lo: lo <= v < lo + 100)
            continue
        rng = re.fullmatch(r"(.+?)\.\.(.+)", part)
        if rng:
            lo, hi = parse(rng.group(1)), parse(rng.group(2))
            if lo is None or hi is None:
                raise ValueError(f"bad range '{part}'")
            alts.append(lambda v, lo=lo, hi=hi: lo <= v <= hi)
            continue
        m = re.fullmatch(r"(>=|<=|>|<|=)?(.+)", part)
        num = parse(m.group(2)) if m else None
        if num is None:
            raise ValueError(f"bad number '{part}'")
        alts.append(lambda v, op=m.group(1) or "", num=num: _compare(op, v, num))
    if not alts:
        raise ValueError("empty value")

    def pred(row: LogRow, ctx: Ctx) -> bool:
        v = get(row, ctx)
        return v is not None and any(a(v) for a in alts)
    return pred


def _text(value: str, get: Callable[[LogRow], str]) -> Pred:
    m = re.fullmatch(r"/(.+)/(i?)", value, flags=re.S)
    if m and (_REGEX_META & set(m.group(1)) or " " in m.group(1)):
        rx = re.compile(m.group(1), re.I)
        return lambda row, ctx: rx.search(get(row)) is not None
    alts = [a.lower() for a in value.split(",") if a]
    if not alts:
        raise ValueError("empty value")
    return lambda row, ctx: any(a in get(row).lower() for a in alts)


def _exact(value: str, get: Callable[[LogRow], str]) -> Pred:
    alts = {a.lower() for a in value.split(",") if a}
    return lambda row, ctx: get(row).lower() in alts


_LEVELS = {"err": "error", "error": "error", "warn": "warning", "warning": "warning", "info": "info"}


def _build_field(field_name: str, value: str) -> Pred:
    f = _ALIASES.get(field_name)
    if f is None:
        raise ValueError(f"unknown field '{field_name}'")
    if f == "level":
        want = set()
        for v in value.lower().split(","):
            if v not in _LEVELS:
                raise ValueError(f"unknown level '{v}'")
            want.add(_LEVELS[v])
        return lambda row, ctx: row.level in want
    if f == "cat":
        return _exact(value, lambda r: r.category)
    if f == "status":
        return _numeric(value, lambda r, c: r.status,
                        lambda s: float(s) if re.fullmatch(r"\d+", s) else None, allow_class=True)
    if f == "id":
        return _numeric(value, lambda r, c: r.id, lambda s: float(s) if re.fullmatch(r"\d+", s) else None)
    if f == "latency":
        return _numeric(value, lambda r, c: r.latency_ms,
                        lambda s: (None if (d := _duration(s, "ms")) is None else d * 1000.0))
    if f in ("age", "since"):
        if f == "since":
            value = "<" + value

        def get_age(r: LogRow, c: Ctx):
            return c.now - r.ts if r.ts else None
        return _numeric(value, get_age, lambda s: _duration(s, "s"))
    if f == "method":
        return _exact(value, lambda r: r.display[0])
    if f == "path":
        return _text(value, lambda r: r.display[1] if not r.path else r.path)
    if f == "user":
        return _text(value, lambda r: f"{r.username or ''} {r.user_id or ''}")
    if f == "via":
        return _exact(value, lambda r: r.via or "")
    if f == "origin":
        return _exact(value, lambda r: r.origin)
    if f == "action":
        return _text(value, lambda r: r.action)
    if f == "detail":
        return _text(value, lambda r: r.detail or "")
    if f == "meta":
        return _text(value, lambda r: json.dumps(r.meta or {}, default=str))
    if f == "deep":
        return _text(value, lambda r: json.dumps(r.to_dict(), ensure_ascii=False, default=str))
    if f == "conn":
        want = {("main" if v.strip().lower() in ("", "default", "main") else v.strip().lower())
                for v in value.split(",") if v.strip()}
        if not want:
            raise ValueError("empty value")
        return lambda row, ctx: (row.conn or "main").lower() in want
    if f == "trace":
        return _text(value, lambda r: r.trace_id)
    if f == "is":
        kinds: dict[str, Pred] = {
            "error": lambda r, c: r.level == "error",
            "warn": lambda r, c: r.level == "warning",
            "warning": lambda r, c: r.level == "warning",
            "info": lambda r, c: r.level == "info",
            "failed": lambda r, c: r.status is not None and r.status >= 400,
            "ok": lambda r, c: r.ok,
            "slow": lambda r, c: r.latency_ms is not None and r.latency_ms >= SLOW_MS,
            "pinned": lambda r, c: r.key in c.pinned,
            "fe": lambda r, c: r.origin == "FE",
            "be": lambda r, c: r.origin == "BE",
        }
        chosen = []
        for v in value.lower().split(","):
            if v not in kinds:
                raise ValueError(f"unknown is:{v}")
            chosen.append(kinds[v])
        return lambda row, ctx: any(k(row, ctx) for k in chosen)
    raise ValueError(f"unsupported field '{field_name}'")


def _free(value: str) -> Pred:
    m = re.fullmatch(r"/(.+)/", value, flags=re.S)
    if m and (_REGEX_META & set(m.group(1)) or " " in m.group(1)):
        rx = re.compile(m.group(1), re.I)
        return lambda row, ctx: rx.search(row.haystack) is not None
    needle = value.lower()
    return lambda row, ctx: needle in row.haystack


def parse(text: str) -> Query:
    q = Query(raw=text)
    for tok in tokenize(text):
        neg = False
        while tok[:1] in ("-", "!") and len(tok) > 1:
            neg = not neg
            tok = tok[1:]
        if not tok:
            continue
        try:
            fm = re.fullmatch(r"([A-Za-z_]+):(.*)", tok, flags=re.S)
            if fm and fm.group(1).lower() in _ALIASES:
                if fm.group(2) == "":
                    continue  # typing "level:" — ignore until a value arrives
                pred = _build_field(fm.group(1).lower(), fm.group(2))
            else:
                pred = _free(tok)
        except (ValueError, re.error) as e:
            q.errors.append(str(e))
            continue
        if neg:
            q.preds.append(lambda row, ctx, p=pred: not p(row, ctx))
        else:
            q.preds.append(pred)
    return q


def quote_value(v: str) -> str:
    return f'"{v}"' if re.search(r"\s", v) else v
