"""HTTP/SSE client for the Rama platform activity log (pure Python, no Qt).

Talks to the same endpoints the web Logs page uses:
  GET    /api/logs?limit=N          list (principal-scoped)
  GET    /api/logs/export?format=csv
  DELETE /api/logs?scope=own        purge own rows (CSRF required)
  GET    /api/logs/stream           SSE live tail
  POST   /api/auth/dev-login        local dev session bootstrap
  GET    /api/auth/me               session + csrf token
"""

from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from typing import Callable, Iterable

DEFAULT_BASE = "http://localhost:5173"  # vite dev proxy -> backend /api

_HTTP_VERBS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")


@dataclass
class LogRow:
    id: int
    ts: float
    category: str
    action: str
    detail: str | None
    status: int | None
    method: str | None
    path: str | None
    user_id: str | None
    username: str | None
    via: str | None
    latency_ms: float | None
    meta: dict | None = field(default_factory=dict)
    conn: str = ""  # named connection this row arrived through ("" = default)

    # -- classification ----------------------------------------------------
    @property
    def level(self) -> str:
        """error / warning / info. Status wins; else an explicit meta.level."""
        if self.status is not None:
            if self.status >= 500:
                return "error"
            if self.status >= 400:
                return "warning"
            return "info"
        lvl = str((self.meta or {}).get("level") or "").lower()
        if lvl in ("error", "err", "fatal", "critical"):
            return "error"
        if lvl in ("warn", "warning"):
            return "warning"
        return "info"

    @property
    def ok(self) -> bool:
        return self.status is None or self.status < 400

    @property
    def origin(self) -> str:
        """'FE' for browser-posted events, 'BE' for everything else."""
        return "FE" if (self.via or "").lower() == "browser" else "BE"

    @property
    def who(self) -> str:
        return self.username or self.user_id or ""

    @property
    def key(self) -> tuple:
        """Identity used to de-duplicate rows seen through several feeds."""
        return (self.id, round(self.ts, 3), self.action, self.path)

    # -- display helpers (cached; rows are effectively immutable) ----------
    @cached_property
    def display(self) -> tuple[str, str]:
        """(method, target) for the Request column."""
        if self.method and self.path:
            return self.method.upper(), self.path
        act = self.action or ""
        head, _, rest = act.partition(" ")
        if head.upper() in _HTTP_VERBS and rest:
            return head.upper(), rest.strip()
        return (self.method or "").upper(), self.path or act

    @cached_property
    def hms(self) -> str:
        return datetime.fromtimestamp(self.ts).strftime("%H:%M:%S") if self.ts else "--:--:--"

    @cached_property
    def millis(self) -> str:
        return f".{int((self.ts % 1) * 1000):03d}" if self.ts else ""

    @cached_property
    def iso(self) -> str:
        return datetime.fromtimestamp(self.ts).isoformat(timespec="milliseconds") if self.ts else ""

    @property
    def trace_id(self) -> str:
        """Correlation id shared across FE/BE rows, if the platform sent one."""
        m = self.meta or {}
        for k in ("trace_id", "request_id", "correlation_id", "trace", "req_id"):
            v = m.get(k)
            if v:
                return str(v)
        return ""

    @cached_property
    def haystack(self) -> str:
        parts = [self.action, self.detail or "", self.path or "", self.method or "",
                 self.category, self.who, self.via or ""]
        if self.meta:
            try:
                parts.append(json.dumps(self.meta, ensure_ascii=False, default=str))
            except Exception:  # noqa: BLE001
                pass
        return "\n".join(parts).lower()

    def to_dict(self) -> dict:
        return {
            "id": self.id, "ts": self.ts, "category": self.category, "action": self.action,
            "detail": self.detail, "status": self.status, "method": self.method,
            "path": self.path, "user_id": self.user_id, "username": self.username,
            "via": self.via, "latency_ms": self.latency_ms, "meta": self.meta or {},
            "conn": self.conn,
        }


def _num(v, cast):
    try:
        return cast(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def row_from_api(raw: dict) -> LogRow:
    meta = raw.get("meta")
    return LogRow(
        id=int(_num(raw.get("id"), float) or 0),
        ts=float(_num(raw.get("ts"), float) or 0),
        category=str(raw.get("category") or ""),
        action=str(raw.get("action") or ""),
        detail=raw.get("detail"),
        status=_num(raw.get("status"), int),
        method=raw.get("method"),
        path=raw.get("path"),
        user_id=raw.get("user_id"),
        username=raw.get("username"),
        via=raw.get("via"),
        latency_ms=_num(raw.get("latency_ms"), float),
        meta=meta if isinstance(meta, dict) else {},
        conn=str(raw.get("conn") or ""),
    )


def rows_from_payload(data) -> list[LogRow]:
    """Accept a row, a list of rows, {'logs': [...]}, or {'log'|'row'|'data': {...}}."""
    if isinstance(data, list):
        return [row_from_api(r) for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        if isinstance(data.get("logs"), list):
            return rows_from_payload(data["logs"])
        for k in ("log", "row", "data"):
            if isinstance(data.get(k), dict):
                return [row_from_api(data[k])]
        if "action" in data or "category" in data:
            return [row_from_api(data)]
    return []


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class StreamIdle(Exception):
    """The SSE connection went quiet past the idle timeout (not an error)."""


class LogClient:
    """Synchronous client; call from worker threads, emit via Qt signals."""

    def __init__(self, base_url: str = DEFAULT_BASE):
        self.base = base_url.rstrip("/")
        self._csrf: str | None = None
        self._cookies: dict[str, str] = {}
        self._me: dict | None = None
        self._lock = threading.RLock()
        self._stream_res = None
        self._last_log_id = 0

    # -- low level ---------------------------------------------------------
    def _cookie_header(self) -> str | None:
        with self._lock:
            if not self._cookies:
                return None
            return "; ".join(f"{k}={v}" for k, v in self._cookies.items())

    def _store_cookies(self, headers) -> None:
        with self._lock:
            for sc in headers.get_all("Set-Cookie") or []:
                kv = sc.split(";", 1)[0].strip()
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    self._cookies[k.strip()] = v.strip()

    def _request(self, method: str, path: str, *, body: dict | None = None,
                 raw: bool = False, timeout: float = 30.0):
        url = f"{self.base}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "text/csv" if raw else "application/json")
        req.add_header("X-Rama-Client", "master-log-gui")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self._csrf and method not in ("GET", "HEAD", "OPTIONS"):
            req.add_header("X-CSRF-Token", self._csrf)
        cookie = self._cookie_header()
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                self._store_cookies(res.headers)
                payload = res.read()
                return payload if raw else json.loads(payload or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise ApiError(e.code, detail) from e
        except urllib.error.URLError as e:
            raise ConnectionError(str(e.reason)) from e

    def _call(self, method: str, path: str, **kw):
        """_request with one transparent re-login on 401/403."""
        try:
            return self._request(method, path, **kw)
        except ApiError as e:
            if e.status not in (401, 403):
                raise
            self.ensure_session(force=True)
            return self._request(method, path, **kw)

    # -- auth --------------------------------------------------------------
    def ensure_session(self, force: bool = False) -> dict:
        """Return /api/auth/me; fall back to dev-login when logged out."""
        with self._lock:
            if self._me is not None and not force:
                return self._me
            try:
                me = self._request("GET", "/api/auth/me")
            except ApiError as e:
                if e.status != 401:
                    raise
                me = {}
            if not me.get("user"):
                # /api/auth/me returns 200 {"user": null} when logged out —
                # dev-login bootstraps a local session (dev builds only).
                me = self._request("POST", "/api/auth/dev-login", body={})
            self._csrf = me.get("csrf_token") or self._csrf
            self._me = me
            return me

    # -- logs --------------------------------------------------------------
    def list_logs(self, limit: int = 500) -> list[LogRow]:
        self.ensure_session()
        rows = rows_from_payload(self._call("GET", f"/api/logs?limit={int(limit)}"))
        self._last_log_id = max(
            self._last_log_id, max((row.id for row in rows), default=0))
        return rows

    def export_csv(self) -> bytes:
        self.ensure_session()
        return self._call("GET", "/api/logs/export?format=csv&limit=20000", raw=True)

    def clear_own(self) -> int:
        self.ensure_session()
        data = self._call("DELETE", "/api/logs?scope=own")
        return int(data.get("removed", 0))

    # -- live tail ---------------------------------------------------------
    def close_stream(self) -> None:
        """Abort a blocked stream() read from another thread."""
        res = self._stream_res
        if res is not None:
            try:
                res.close()
            except Exception:  # noqa: BLE001
                pass

    def stream(self, on_rows: Callable[[list[LogRow]], None], stop: threading.Event,
               *, on_open: Callable[[], None] | None = None,
               on_beat: Callable[[], None] | None = None,
               idle_timeout: float = 75.0, after_id: int | None = None) -> None:
        """SSE tail. Returns when stop is set; raises on drop/idle so the caller reconnects."""
        self.ensure_session()
        cursor = self._last_log_id if after_id is None else max(0, int(after_id))
        query = urllib.parse.urlencode({"after_id": cursor})
        req = urllib.request.Request(
            f"{self.base}/api/logs/stream?{query}", method="GET")
        req.add_header("Accept", "text/event-stream")
        req.add_header("Cache-Control", "no-cache")
        req.add_header("X-Rama-Client", "master-log-gui")
        cookie = self._cookie_header()
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            res = urllib.request.urlopen(req, timeout=idle_timeout)
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.read().decode("utf-8", "replace")[:300]) from e
        except urllib.error.URLError as e:
            raise ConnectionError(str(e.reason)) from e
        self._stream_res = res
        try:
            if on_open:
                on_open()
            data_lines: list[str] = []
            while not stop.is_set():
                try:
                    line = res.readline()
                except (socket.timeout, TimeoutError) as e:
                    raise StreamIdle() from e
                except (OSError, ValueError) as e:
                    if stop.is_set():
                        return
                    raise ConnectionError(str(e)) from e
                if not line:
                    if stop.is_set():
                        return
                    raise ConnectionError("stream closed by server")
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                if text == "":
                    if data_lines:
                        payload = "\n".join(data_lines)
                        data_lines = []
                        try:
                            rows = rows_from_payload(json.loads(payload))
                        except ValueError:
                            rows = []
                        if rows:
                            self._last_log_id = max(
                                self._last_log_id, max((row.id for row in rows), default=0))
                            on_rows(rows)
                    continue
                if text.startswith(":"):
                    if on_beat:
                        on_beat()
                    continue
                if text.startswith("data:"):
                    d = text[5:]
                    data_lines.append(d[1:] if d.startswith(" ") else d)
        finally:
            self._stream_res = None
            try:
                res.close()
            except Exception:  # noqa: BLE001
                pass

    def poll_once(self, seen_ids: set) -> Iterable[LogRow]:
        """Fallback when SSE is unavailable: fetch recent rows, return unseen ones."""
        rows = self.list_logs(limit=200)
        new = [r for r in rows if r.key not in seen_ids]
        for r in new:
            seen_ids.add(r.key)
        return sorted(new, key=lambda r: (r.ts, r.id))
