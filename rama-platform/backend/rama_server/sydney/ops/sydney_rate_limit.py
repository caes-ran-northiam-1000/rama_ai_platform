"""Persistent SQLite rate limiter for Sydney.

Use this to replace or supplement an in-memory limiter when Rama runs with
multiple workers or must survive restarts. It uses a sliding-window counter.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path


class SQLiteRateLimiter:
    def __init__(self, path: str | Path, window_seconds: int = 60) -> None:
        self.path = Path(path)
        self.window_seconds = window_seconds
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
        self._connection.execute("PRAGMA busy_timeout=10000")
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sydney_rate_limits (
                bucket TEXT PRIMARY KEY,
                window_start REAL NOT NULL,
                count INTEGER NOT NULL
            )
            """
        )
        self._connection.commit()

    def allow(self, identity: str, route: str, limit: int) -> tuple[bool, int]:
        if limit <= 0:
            raise ValueError("rate limit must be positive")
        now = time.time()
        bucket = f"{identity}:{route}"
        window_start = now - self.window_seconds

        with self._connection:
            row = self._connection.execute(
                "SELECT window_start, count FROM sydney_rate_limits WHERE bucket = ?",
                (bucket,),
            ).fetchone()

            if row is None or row[0] < window_start:
                self._connection.execute(
                    """
                    INSERT INTO sydney_rate_limits (bucket, window_start, count)
                    VALUES (?, ?, 1)
                    ON CONFLICT(bucket) DO UPDATE SET
                        window_start = excluded.window_start,
                        count = 1
                    """,
                    (bucket, now, ),
                )
                self._connection.commit()
                return True, limit - 1

            count = int(row[1])
            if count >= limit:
                return False, 0

            self._connection.execute(
                "UPDATE sydney_rate_limits SET count = count + 1 WHERE bucket = ?",
                (bucket,),
            )
            self._connection.commit()
            return True, limit - count - 1

    def close(self) -> None:
        self._connection.close()
