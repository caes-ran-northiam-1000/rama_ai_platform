from __future__ import annotations
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from .models import LogEvent

class LogStore:
    """Thread-safe SQLite event store."""
    def __init__(self, path):
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        with self._connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("""CREATE TABLE IF NOT EXISTS log_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL, timestamp TEXT NOT NULL,
                level TEXT NOT NULL, source TEXT NOT NULL, application TEXT NOT NULL,
                pid INTEGER, event TEXT NOT NULL, correlation_id TEXT NOT NULL,
                message TEXT NOT NULL, details_json TEXT NOT NULL)""")
            con.execute("CREATE INDEX IF NOT EXISTS idx_log_timestamp ON log_events(timestamp)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_log_level ON log_events(level)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_log_source ON log_events(source)")
            con.commit()

    @contextmanager
    def _connect(self):
        """Commit on success, roll back on error, and always close (sqlite3's own
        context manager does not close, which leaks a handle per call)."""
        con = sqlite3.connect(str(self.path), timeout=5)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally:
            con.close()

    def count(self) -> int:
        with self._lock, self._connect() as con:
            return con.execute("SELECT COUNT(*) FROM log_events").fetchone()[0]

    def add(self, event: LogEvent):
        d = event.as_dict()
        with self._lock, self._connect() as con:
            con.execute("""INSERT OR IGNORE INTO log_events
                (event_id,timestamp,level,source,application,pid,event,correlation_id,message,details_json)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (d["event_id"], d["timestamp"], d["level"], d["source"],
                 d["application"], d["pid"], d["event"], d["correlation_id"],
                 d["message"], json.dumps(d["details"], ensure_ascii=False)))
            con.commit()

    def query(self, *, text="", level="ALL", source="ALL", limit=2500):
        clauses, args = [], []
        if text:
            clauses.append("(message LIKE ? ESCAPE '\\' OR application LIKE ? ESCAPE '\\' "
                           "OR correlation_id LIKE ? ESCAPE '\\')")
            esc = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            p = f"%{esc}%"; args.extend((p, p, p))
        if level and level != "ALL":
            clauses.append("level = ?"); args.append(level)
        if source and source != "ALL":
            clauses.append("source = ?"); args.append(source)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        args.append(max(1, min(int(limit), 10000)))
        with self._lock, self._connect() as con:
            rows = con.execute("SELECT * FROM log_events" + where +
                               " ORDER BY id DESC LIMIT ?", args).fetchall()
        result = []
        for row in reversed(rows):
            d = dict(row); d["details"] = json.loads(d.pop("details_json") or "{}")
            result.append(d)
        return result

    def clear(self):
        with self._lock, self._connect() as con:
            con.execute("DELETE FROM log_events"); con.commit()

    def sources(self):
        with self._lock, self._connect() as con:
            return [r[0] for r in con.execute(
                "SELECT DISTINCT source FROM log_events ORDER BY source").fetchall()]

    def prune(self, keep=100000):
        keep = max(1000, int(keep))
        with self._lock, self._connect() as con:
            con.execute("DELETE FROM log_events WHERE id NOT IN "
                        "(SELECT id FROM log_events ORDER BY id DESC LIMIT ?)", (keep,))
            con.commit()
