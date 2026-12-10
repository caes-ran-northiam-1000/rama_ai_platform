"""Replay & recording: load log files (.ndjson/.jsonl/.json/.csv/.log) back into
the panes, and record live sessions to NDJSON for later replay.

ReplaySource is a duck-typed Feed: same signals (history/live/state/notice/purged)
so LogPane can subscribe to it like any other source.
"""

from __future__ import annotations

import csv
import io
import json
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .client import LogRow, rows_from_payload

TEXT_EXTS = {".log", ".txt"}
DATA_EXTS = {".ndjson", ".jsonl", ".json", ".csv"}


def rows_from_file(path: str) -> list[LogRow]:
    """Parse a log file into LogRows (best effort per format)."""
    p = Path(path)
    ext = p.suffix.lower()
    text = p.read_text(encoding="utf-8", errors="replace")
    rows: list[LogRow] = []
    if ext in (".ndjson", ".jsonl") or (ext == "" and "\n" in text):
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.extend(rows_from_payload(json.loads(line)))
            except ValueError:
                continue
    elif ext == ".json":
        try:
            rows = rows_from_payload(json.loads(text))
        except ValueError:
            rows = []
    elif ext == ".csv":
        rows = _rows_from_csv(text)
    else:  # .log / .txt — one event per line
        base = time.time() - max(1, len(text.splitlines()))
        for i, line in enumerate(text.splitlines()):
            line = line.strip()
            if line:
                rows.append(LogRow(id=i + 1, ts=base + i, category="file", action=line,
                                   detail=None, status=None, method=None, path=None,
                                   user_id=None, username=None, via="file", latency_ms=None,
                                   meta={"source": str(p)}))
    rows.sort(key=lambda r: (r.ts, r.id))
    return rows


def _rows_from_csv(text: str) -> list[LogRow]:
    rdr = csv.DictReader(io.StringIO(text))
    out = []
    for i, d in enumerate(rdr):
        try:
            ts = float(d.get("ts") or 0) or time.time()
        except ValueError:
            ts = time.time()
        meta = {}
        raw_meta = d.get("meta")
        if raw_meta:
            try:
                meta = json.loads(raw_meta)
            except ValueError:
                meta = {"meta": raw_meta}
        out.append(LogRow(
            id=i + 1, ts=ts, category=d.get("category") or "file",
            action=d.get("action") or "", detail=d.get("detail") or None,
            status=int(d["status"]) if str(d.get("status") or "").isdigit() else None,
            method=d.get("method") or None, path=d.get("path") or None,
            user_id=d.get("user_id") or None, username=d.get("user") or d.get("username") or None,
            via=d.get("via") or "file",
            latency_ms=float(d["latency_ms"]) if str(d.get("latency_ms") or "").replace(".", "", 1).isdigit() else None,
            meta=meta))
    return out


class ReplaySource(QObject):
    """Feeds rows from a file into panes, paced at `speed`× log time (or instantly)."""

    history = Signal(object)
    live = Signal(object)
    state = Signal(str, str)
    notice = Signal(str)
    purged = Signal(int)

    def __init__(self, name: str = "replay", conn: str = "", parent=None):
        super().__init__(parent)
        self.name = name
        self.conn = conn
        self.path = ""
        self.rows: list[LogRow] = []
        self.speed = 60.0       # log-seconds per real second
        self.last_state = ("idle", "")
        self.last_beat = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)
        self._idx = 0
        self._t0 = 0.0
        self._start_ts = 0.0
        self._span = 0.0

    # Feed-compatible surface ----------------------------------------------------
    @property
    def url(self) -> str:
        return f"replay:{self.path}" if self.path else "replay:—"

    @property
    def client(self):
        return None

    def stop(self) -> None:
        self._timer.stop()

    def start(self) -> None:
        self._timer.start()

    def refresh(self) -> None:
        if self.rows:
            self._begin(instant=True)

    def set_url(self, url: str) -> None:  # pragma: no cover - not used for replay
        pass

    def set_enabled(self, on: bool) -> None:
        if on:
            self.start()
        else:
            self.stop()

    # loading / playback -----------------------------------------------------------
    def load(self, path: str, speed: float = 60.0, instant: bool = False) -> int:
        self.stop()
        self.path = path
        self.speed = speed
        self.rows = rows_from_file(path)
        if self.conn:
            for r in self.rows:
                r.conn = self.conn
        self._idx = 0
        self.notice.emit(f"Replay: {len(self.rows):,} rows from {Path(path).name}")
        if not self.rows:
            self.state.emit("idle", "empty file")
            return 0
        self._begin(instant=instant)
        return len(self.rows)

    def _begin(self, instant: bool) -> None:
        self._idx = 0
        self._start_ts = self.rows[0].ts
        self._span = max(1e-6, (self.rows[-1].ts - self.rows[0].ts) or 1.0)
        if instant:
            self.history.emit(list(self.rows))
            self._idx = len(self.rows)
            self._set("idle", "finished")
            return
        self._t0 = time.time()
        self.state.emit("live", f"replaying {self.path} @ {self.speed:g}×")
        self._timer.start()

    def _set(self, state: str, msg: str = "") -> None:
        self.last_state = (state, msg)
        self.state.emit(state, msg)

    def _tick(self) -> None:
        if self._idx >= len(self.rows):
            self._timer.stop()
            self._set("idle", "finished")
            return
        elapsed = (time.time() - self._t0) * self.speed
        target = self._start_ts + elapsed
        batch = []
        while self._idx < len(self.rows) and self.rows[self._idx].ts <= target:
            batch.append(self.rows[self._idx])
            self._idx += 1
        if batch:
            self.live.emit(batch)
            self.last_beat = time.time()
        if self._idx >= len(self.rows):
            self._timer.stop()
            self._set("idle", "finished")


class Recorder:
    """Appends emitted rows to an NDJSON file (thread-safe)."""

    def __init__(self):
        self._fh = None
        self._lock = threading.Lock()
        self.path = ""
        self.count = 0

    @property
    def active(self) -> bool:
        return self._fh is not None

    def start(self, path: str) -> None:
        self.stop()
        self.path = path
        self.count = 0
        self._fh = open(path, "a", encoding="utf-8")

    def stop(self) -> None:
        with self._lock:
            if self._fh is not None:
                try:
                    self._fh.close()
                except OSError:
                    pass
                self._fh = None

    def write(self, rows) -> None:
        with self._lock:
            fh = self._fh
            if fh is None:
                return
            for r in rows:
                try:
                    fh.write(json.dumps(r.to_dict(), ensure_ascii=False, default=str) + "\n")
                    self.count += 1
                except (TypeError, ValueError):
                    continue
            try:
                fh.flush()
            except OSError:
                pass

    def write_rows(self, rows) -> None:  # alias kept for clarity at call sites
        self.write(rows)
