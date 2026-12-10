"""Persistent model registry — SQLite."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path


class ModelRegistry:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS models(
                id TEXT PRIMARY KEY, name TEXT, source TEXT, engine TEXT,
                format TEXT, architecture TEXT, quantization TEXT,
                slot TEXT, remote INTEGER DEFAULT 0, metadata TEXT,
                last_used REAL, created_at REAL)""")

    def _connect(self):
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        return c

    def register(self, model: dict) -> str:
        mid = model.get("id") or f"mdl_{uuid.uuid4().hex[:12]}"
        with self._connect() as c:
            c.execute("""INSERT OR REPLACE INTO models
                (id,name,source,engine,format,architecture,quantization,slot,remote,metadata,last_used,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (mid, model.get("name",""), model.get("source",""), model.get("engine",""),
                 model.get("format",""), model.get("architecture",""), model.get("quantization",""),
                 model.get("slot",""), int(model.get("remote",False)),
                 json.dumps(model.get("metadata",{})), time.time(), time.time()))
        return mid

    def list(self, slot: str | None = None) -> list[dict]:
        q = "SELECT * FROM models" + (" WHERE slot=?" if slot else "")
        args = (slot,) if slot else ()
        with self._connect() as c:
            rows = c.execute(q, args).fetchall()
        return [{k: (json.loads(r[k]) if k=="metadata" else r[k]) for k in r.keys()} for r in rows]

    def get(self, mid: str) -> dict | None:
        with self._connect() as c:
            r = c.execute("SELECT * FROM models WHERE id=?", (mid,)).fetchone()
        return dict(r) if r else None

    def touch(self, mid: str) -> None:
        with self._connect() as c:
            c.execute("UPDATE models SET last_used=? WHERE id=?", (time.time(), mid))
