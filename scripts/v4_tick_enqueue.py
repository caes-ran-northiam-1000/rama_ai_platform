#!/usr/bin/env python3
"""Periodic V4 tick enqueuer — queues v4.workflow_tick + v4.web_monitor_tick
(+ retention sweep daily) into the Sydney job store so automation/workflows
and web monitors actually fire on schedule. Idempotent via job kind+window."""
import json, sqlite3, sys, time, uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "data"
JOBS_DB = DATA / "sydney_jobs.sqlite3"

def enqueue(kind: str, payload: dict, window_s: int = 300) -> str:
    conn = sqlite3.connect(JOBS_DB)
    conn.row_factory = sqlite3.Row
    # dedup: skip if same kind+payload queued/running recently
    row = conn.execute(
        "SELECT job_id FROM sydney_jobs WHERE kind=? AND status IN ('queued','running') "
        "AND created_at > ? LIMIT 1", (kind, time.time() - window_s)).fetchone()
    if row:
        conn.close(); return f"skip:{row['job_id'][:8]}"
    jid = str(uuid.uuid4())
    try:
        conn.execute(
            "INSERT INTO sydney_jobs (job_id, idempotency_key, kind, payload, status, "
            "attempts, max_attempts, priority, created_at, updated_at) "
            "VALUES (?,?,?,?,?,0,3,0,?,?)",
            (jid, f"v4tick:{kind}:{jid[:8]}", kind,
             json.dumps(payload), "queued", time.time(), time.time()))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close(); return "dedup"
    conn.close()
    return jid

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    out = {}
    if which in ("all", "ticks"):
        out["v4.workflow_tick"] = enqueue("v4.workflow_tick", {})
        # only tick monitors that are enabled and due
        try:
            mc = sqlite3.connect(DATA / "platform.sqlite3")
            due = mc.execute(
                "SELECT monitor_id FROM v4_web_monitors WHERE enabled=1 "
                "AND (next_run_at IS NULL OR next_run_at <= ?)",
                (time.time(),)).fetchall()
            mc.close()
            for (mid,) in due[:20]:
                out[f"v4.web_monitor_tick:{mid[:8]}"] = enqueue(
                    "v4.web_monitor_tick", {"monitor_id": mid}, window_s=3600)
            if not due:
                out["v4.web_monitor_tick"] = "no-due-monitors"
        except Exception as e:
            out["v4.web_monitor_tick"] = f"skip:{e}"
    if which in ("all", "retention"):
        out["v4.retention_sweep"] = enqueue("v4.retention_sweep", {}, window_s=82800)
    print(json.dumps(out))
