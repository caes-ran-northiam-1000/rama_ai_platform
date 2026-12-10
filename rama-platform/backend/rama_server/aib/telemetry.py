"""Low-overhead in-process event bus with a durable, separate AIB SQLite store.

Instrumentation never sends query or document text. Subscribers are isolated
from publishers, and the SQLite writer runs in a daemon thread.
"""
from __future__ import annotations

import json
import hashlib
import logging
import queue
import sqlite3
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

log = logging.getLogger("rama.aib")
_FORBIDDEN = {"query", "question", "text", "content", "answer", "prompt", "raw"}


def _safe(payload: dict[str, Any]) -> dict[str, Any]:
    def clean(obj: Any, key: str = "") -> Any:
        lowered = key.casefold()
        secret_field = any(x in lowered for x in ("password", "secret", "api_key", "authorization", "cookie", "credential", "private_key", "bearer")) or lowered in {"token", "access_token", "refresh_token", "csrf_token"}
        if lowered in _FORBIDDEN or secret_field:
            return "<omitted>"
        if isinstance(obj, dict):
            return {str(k): clean(v, str(k)) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [clean(v) for v in obj[:1000]]
        if isinstance(obj, (str, int, float, bool)) or obj is None:
            return obj[:500] if isinstance(obj, str) else obj
        return str(obj)[:500]
    return clean(payload)


class EventBus:
    def __init__(self, max_events: int = 1000) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._handlers: list[Callable[[dict[str, Any]], None]] = []
        self._lock = threading.RLock()
        self._config_version = "unknown"

    def set_config_version(self, snapshot: dict[str, Any]) -> str:
        try:
            encoded = json.dumps(_safe(snapshot), sort_keys=True, default=str, separators=(",", ":"))
            self._config_version = hashlib.sha256(encoded.encode()).hexdigest()[:16]
        except Exception:
            self._config_version = "unknown"
        return self._config_version

    def subscribe(self, handler: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        with self._lock:
            self._handlers.append(handler)
        def unsubscribe() -> None:
            with self._lock:
                if handler in self._handlers:
                    self._handlers.remove(handler)
        return unsubscribe

    def publish(self, topic: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            try:
                from ..observability import current_request_id
                request_id = current_request_id()
            except Exception:
                request_id = None
            event = {"event_id": uuid.uuid4().hex, "topic": str(topic),
                     "timestamp": time.time(), "payload": _safe(payload or {}),
                     "request_id": (payload or {}).get("request_id") or request_id,
                     "config_version": self._config_version}
            event["payload"]["request_id"] = event["request_id"]
            event["status"] = event["payload"].get("status", "ok")
            event["duration_ms"] = event["payload"].get("duration_ms")
            with self._lock:
                self._events.append(event)
                handlers = tuple(self._handlers)
            for handler in handlers:
                try:
                    handler(event)
                except Exception:
                    log.exception("AIB event subscriber failed")
            return event
        except Exception:
            log.exception("AIB event publish failed")
            return {}

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)[-max(0, min(limit, 1000)):]


BUS = EventBus()


class DashboardStore:
    def __init__(self, path: Path, retention_days: int = 7) -> None:
        self.path = Path(path)
        self.retention_days = max(1, retention_days)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=5000)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY, topic TEXT NOT NULL, timestamp REAL NOT NULL,
                    request_id TEXT, status TEXT NOT NULL, duration_ms REAL, payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_aib_events_time ON events(timestamp DESC);
                CREATE INDEX IF NOT EXISTS idx_aib_events_request ON events(request_id);
                CREATE TABLE IF NOT EXISTS config_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL,
                    source TEXT NOT NULL, snapshot TEXT NOT NULL, diff TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS minute_metrics (
                    minute INTEGER NOT NULL, metric TEXT NOT NULL, count INTEGER NOT NULL,
                    errors INTEGER NOT NULL, duration_total REAL NOT NULL,
                    PRIMARY KEY(minute, metric)
                );
            """)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=3)
        try:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn
        finally:
            conn.close()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._writer, daemon=True, name="aib-event-writer")
        self._thread.start()

    def stop(self) -> None:
        thread = self._thread
        if not thread or not thread.is_alive():
            return
        self._queue.join()
        self._queue.put(None)
        thread.join(timeout=2)

    def enqueue(self, event: dict[str, Any]) -> None:
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            log.warning("AIB durable event queue is full; dropping telemetry event")

    def _writer(self) -> None:
        while True:
            event = self._queue.get()
            if event is None:
                return
            try:
                minute = int(event["timestamp"] // 60)
                duration = float(event.get("duration_ms") or 0)
                error = int(event.get("status") == "error")
                with self._connect() as c:
                    c.execute("INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?)", (
                        event["event_id"], event["topic"], event["timestamp"], event.get("request_id"),
                        event.get("status", "ok"), event.get("duration_ms"),
                        json.dumps(event.get("payload") or {}, separators=(",", ":"))))
                    c.execute("INSERT INTO minute_metrics VALUES(?,?,?,?,?) "
                               "ON CONFLICT(minute,metric) DO UPDATE SET count=count+1,errors=errors+excluded.errors,"
                               "duration_total=duration_total+excluded.duration_total",
                               (minute, event["topic"], 1, error, duration))
                    cutoff = time.time() - self.retention_days * 86400
                    c.execute("DELETE FROM events WHERE timestamp < ?", (cutoff,))
                    c.execute("DELETE FROM minute_metrics WHERE minute < ?", (int(cutoff // 60),))
            except Exception:
                log.exception("AIB event persistence failed")
            finally:
                self._queue.task_done()

    def events(self, limit: int = 100, request_id: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 1000))
        with self._connect() as c:
            if request_id:
                rows = c.execute("SELECT * FROM events WHERE request_id=? ORDER BY timestamp", (request_id,))
            else:
                rows = c.execute("SELECT * FROM events ORDER BY timestamp DESC LIMIT ?", (limit,))
            return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def metrics(self, minutes: int = 60) -> list[dict[str, Any]]:
        cutoff = int((time.time() - max(1, min(minutes, 10080)) * 60) // 60)
        with self._connect() as c:
            return [dict(r) for r in c.execute(
                "SELECT minute,metric,count,errors,duration_total FROM minute_metrics WHERE minute>=? ORDER BY minute",
                (cutoff,))]

    def config_history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as c:
            return [{**dict(r), "snapshot": json.loads(r["snapshot"]), "diff": json.loads(r["diff"])}
                    for r in c.execute("SELECT * FROM config_history ORDER BY id DESC LIMIT ?",
                                       (max(1, min(limit, 200)),))]

    def record_config(self, snapshot: dict[str, Any], source: str = "file") -> None:
        safe = _safe(snapshot)
        BUS.set_config_version(safe)
        encoded = json.dumps(safe, sort_keys=True, default=str)
        change = None
        with self._lock, self._connect() as c:
            row = c.execute("SELECT snapshot FROM config_history ORDER BY id DESC LIMIT 1").fetchone()
            if row and row[0] == encoded:
                return
            old = json.loads(row[0]) if row else {}
            diff = {k: {"old": old.get(k), "new": v} for k, v in safe.items() if old.get(k) != v}
            c.execute("INSERT INTO config_history(timestamp,source,snapshot,diff) VALUES(?,?,?,?)",
                      (time.time(), source, encoded, json.dumps(diff, sort_keys=True, default=str)))
            change = diff
        if change:
            BUS.publish("config.updated", {"source": source, "change_count": len(change), "diff": change})


@contextmanager
def traced_stage(topic: str, **metadata: Any) -> Iterator[dict[str, Any]]:
    started = time.perf_counter()
    state = {"status": "ok"}
    BUS.publish("pipeline.stage_changed", {**metadata, "stage": topic, "status": "running"})
    try:
        yield state
    except Exception as exc:
        state["status"] = "error"
        state["error_type"] = type(exc).__name__
        raise
    finally:
        BUS.publish(topic, {**metadata, **state, "duration_ms": round((time.perf_counter()-started)*1000, 2)})
        BUS.publish("pipeline.stage_changed", {**metadata, "stage": topic, "status": state["status"]})
