"""Lightweight observability layer (stdlib only).

Three concerns, all in-memory and bounded:

- ``emit(level, event, **fields)`` — structured JSON log lines on the
  ``rama.observability`` logger. Sensitive field names (passwords, tokens,
  secrets, API keys, cookies, …) are redacted before serialization.
- ``RequestMetricsMiddleware`` — pure-ASGI middleware that records
  method/path/status/duration into a bounded ring buffer, tagged with a
  per-request ``request_id`` that is also exposed via a contextvar so
  downstream code (e.g. the pipeline token hook) can correlate.
- ``record_tokens(...)`` / ``snapshot()`` — token-usage accounting plus a
  single read-only snapshot of request metrics and token totals.

Integration point for exact token counts: ``AnswerPipeline.run`` yields a
``done`` event whose ``telemetry`` carries ``est_prompt_tokens`` /
``est_output_tokens`` (see ``rag/pipeline.py::_turn_telemetry``). ``app.py``
wraps ``st.pipeline.run`` to forward those into ``record_tokens``; any other
caller of the ledger (OpenAI router, batch jobs) can call
``observability.record_tokens(user_id=..., prompt_tokens=..., completion_tokens=...)``
directly.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections import deque
from contextvars import ContextVar
from typing import Any

_LOG = logging.getLogger("rama.observability")

# Field names whose values must never reach a log line or snapshot payload.
_SENSITIVE_RE = re.compile(
    r"(pass(word|wd|phrase)?|secret|token|api[_-]?key|authorization|auth[_-]?"
    r"(header|token)?|cookie|session|csrf|credential|private[_-]?key|bearer)",
    re.IGNORECASE,
)
_MAX_FIELD_STR = 500
_REDACTED = "<redacted>"

_request_id_var: ContextVar[str | None] = ContextVar("rama_request_id", default=None)


def new_request_id() -> str:
    return uuid.uuid4().hex


def current_request_id() -> str | None:
    return _request_id_var.get()


def _safe_value(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _MAX_FIELD_STR:
        return value[:_MAX_FIELD_STR] + "…"
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    try:
        return json.loads(json.dumps(value, default=str))
    except Exception:  # noqa: BLE001 - never let logging break a request
        return repr(value)[:_MAX_FIELD_STR]


def _redact_value(key: Any, value: Any) -> Any:
    if _SENSITIVE_RE.search(str(key)):
        return _REDACTED
    if isinstance(value, dict):
        return {str(k): _redact_value(k, v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value("", item) for item in value]
    return _safe_value(value)


def _redact(fields: dict[str, Any]) -> dict[str, Any]:
    return {str(key): _redact_value(key, value) for key, value in fields.items()}


def emit(level: str, event: str, **fields: Any) -> None:
    """Emit one structured JSON log record. Never raises."""
    try:
        payload: dict[str, Any] = {
            "ts": round(time.time(), 3),
            "level": str(level).lower(),
            "event": str(event),
        }
        rid = fields.pop("request_id", None) or current_request_id()
        if rid:
            payload["request_id"] = rid
        payload.update(_redact(fields))
        _LOG.log(getattr(logging, str(level).upper(), logging.INFO),
                 json.dumps(payload, ensure_ascii=False))
    except Exception:  # noqa: BLE001 - observability must not break requests
        pass


class MetricsCollector:
    """Bounded ring buffer of request metric entries + running totals."""

    def __init__(self, maxlen: int = 500) -> None:
        self._entries: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._count = 0
        self._errors = 0
        self._total_ms = 0.0

    def record(self, *, method: str, path: str, status: int,
               duration_ms: float, request_id: str | None = None,
               ts: float | None = None) -> None:
        self._entries.append({
            "ts": round(ts if ts is not None else time.time(), 3),
            "request_id": request_id,
            "method": method,
            "path": path,
            "status": status,
            "duration_ms": round(duration_ms, 2),
        })
        self._count += 1
        self._total_ms += duration_ms
        if status >= 500:
            self._errors += 1

    def entries(self) -> list[dict[str, Any]]:
        return list(self._entries)

    def totals(self) -> dict[str, Any]:
        return {
            "count": self._count,
            "errors": self._errors,
            "avg_ms": round(self._total_ms / self._count, 2) if self._count else 0.0,
        }

    def reset(self) -> None:
        self._entries.clear()
        self._count = self._errors = 0
        self._total_ms = 0.0


class TokenLedger:
    """Token-usage accumulator: global totals, per-user totals, recent rows."""

    def __init__(self, maxlen: int = 200) -> None:
        self._totals = {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self._per_user: dict[str, dict[str, int]] = {}
        self._recent: deque[dict[str, Any]] = deque(maxlen=maxlen)

    def record(self, user_id: str | None = None, prompt_tokens: float = 0,
               completion_tokens: float = 0, request_id: str | None = None,
               kind: str = "chat") -> None:
        prompt = int(prompt_tokens or 0)
        completion = int(completion_tokens or 0)
        row = {"ts": round(time.time(), 3), "request_id": request_id,
               "user_id": user_id, "kind": kind,
               "prompt_tokens": prompt, "completion_tokens": completion}
        self._recent.append(row)
        self._totals["requests"] += 1
        self._totals["prompt_tokens"] += prompt
        self._totals["completion_tokens"] += completion
        key = user_id or "anonymous"
        bucket = self._per_user.setdefault(key, {"requests": 0, "prompt_tokens": 0,
                                                 "completion_tokens": 0})
        bucket["requests"] += 1
        bucket["prompt_tokens"] += prompt
        bucket["completion_tokens"] += completion

    def snapshot(self) -> dict[str, Any]:
        return {
            "totals": dict(self._totals),
            "per_user": {k: dict(v) for k, v in self._per_user.items()},
            "recent": list(self._recent),
        }

    def reset(self) -> None:
        self._totals = {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self._per_user.clear()
        self._recent.clear()


# ---- module-level singletons used by app wiring -----------------------------
_collector = MetricsCollector()
_tokens = TokenLedger()


def record_tokens(user_id: str | None = None, prompt_tokens: float = 0,
                  completion_tokens: float = 0, *, request_id: str | None = None,
                  kind: str = "chat") -> None:
    """Record token usage for one generation. Safe to call from any code path."""
    try:
        _tokens.record(user_id=user_id, prompt_tokens=prompt_tokens,
                       completion_tokens=completion_tokens,
                       request_id=request_id or current_request_id(), kind=kind)
    except Exception:  # noqa: BLE001
        pass


def snapshot() -> dict[str, Any]:
    """Read-only observability snapshot: requests ring buffer + totals + tokens."""
    return {
        "requests": _collector.entries(),
        "totals": _collector.totals(),
        "tokens": _tokens.snapshot(),
    }


def usage_for_user(user_id: str | None, *, period_days: int = 30,
                   now: float | None = None) -> dict[str, Any]:
    """Caller-scoped usage rollup for the last ``period_days`` days.

    Token/request counts come from ``TokenLedger._recent`` rows matching
    ``user_id`` inside the window. Caveats:

    - ``_recent`` is a bounded deque (200 rows), so for very high-volume
      users the window may undercount — the per-user lifetime totals in
      ``snapshot()["tokens"]["per_user"]`` have no timestamps and cannot
      be windowed.
    - Per-user HTTP metrics (``errors``/``avg_ms``) are ``None``:
      ``MetricsCollector`` entries carry no user attribution, and the
      token ledger does not record status or latency. Global request
      metrics remain available via ``snapshot()["totals"]`` / monitor.
    """
    cutoff = (now if now is not None else time.time()) - period_days * 86400
    prompt = completion = requests = 0
    for row in _tokens._recent:
        if row.get("user_id") != user_id:
            continue
        if (row.get("ts") or 0) < cutoff:
            continue
        prompt += int(row.get("prompt_tokens") or 0)
        completion += int(row.get("completion_tokens") or 0)
        requests += 1
    return {
        "tokens": {"prompt": prompt, "completion": completion,
                   "total": prompt + completion},
        "requests": {"count": requests, "errors": None, "avg_ms": None},
        "period_days": period_days,
    }


def reset() -> None:
    """Clear all in-memory observability state (tests, app shutdown)."""
    _collector.reset()
    _tokens.reset()


class RequestMetricsMiddleware:
    """Pure-ASGI middleware: times requests into the ring buffer.

    Only ``http`` scopes whose path starts with one of ``prefixes`` are
    recorded (default ``/api`` + ``/v1`` — same surface as ActivityMiddleware,
    so static assets and health probes don't flood the buffer). Emits a
    structured ``http.error``/``http.slow`` log line for failures and
    requests slower than ``slow_ms``.
    """

    def __init__(self, app, collector: MetricsCollector | None = None,
                 prefixes: tuple[str, ...] = ("/api", "/v1"),
                 slow_ms: float = 5000.0) -> None:
        self.app = app
        self._collector = collector if collector is not None else _collector
        self._prefixes = prefixes
        self._slow_ms = slow_ms

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not path.startswith(self._prefixes):
            await self.app(scope, receive, send)
            return

        request_id = new_request_id()
        token = _request_id_var.set(request_id)
        method = scope.get("method", "")
        start = time.perf_counter()
        status = 500
        try:
            async def send_wrapper(message):
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                await send(message)

            try:
                await self.app(scope, receive, send_wrapper)
            finally:
                duration_ms = (time.perf_counter() - start) * 1000
                try:
                    self._collector.record(method=method, path=path,
                                           status=status, duration_ms=duration_ms,
                                           request_id=request_id)
                    if status >= 500:
                        emit("warning", "http.error", method=method, path=path,
                             status=status, duration_ms=round(duration_ms, 2))
                    elif duration_ms >= self._slow_ms:
                        emit("warning", "http.slow", method=method, path=path,
                             status=status, duration_ms=round(duration_ms, 2))
                except Exception:  # noqa: BLE001
                    pass
        finally:
            _request_id_var.reset(token)
