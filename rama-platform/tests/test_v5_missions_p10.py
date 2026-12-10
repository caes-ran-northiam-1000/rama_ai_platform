"""Prompt 10 — member-facing mission list, metadata and project linkage."""
from __future__ import annotations

import sqlite3


from rama_server.v5.execution.mission_service import MissionExecutionService
from rama_server.v5.execution.coordinator import MissionContext
from rama_server.v5.execution.graph import TaskNode
from rama_server.v5.execution.policy import ExecutionLimits


class _FakeRuntime:
    def __init__(self):
        self.jobs = {}
        self._n = 0

    def submit(self, sub):
        self._n += 1
        jid = f"job-{self._n}"
        self.jobs[jid] = {"state": "succeeded"}
        return jid

    def status(self, job_id):
        return self.jobs.get(job_id, {"state": "succeeded"})

    def cancel(self, job_id):
        return True


def _svc(tmp_path):
    return MissionExecutionService(tmp_path / "m.sqlite3", _FakeRuntime())


def _node(tid, deps=()):
    return TaskNode(id=tid, kind="agent.task",
                    payload={"objective": f"do {tid}", "agent_id": "a1"},
                    dependencies=tuple(deps))


def _start(svc, mid, user="u1", meta=None):
    ctx = MissionContext(mission_id=mid, run_id=f"r-{mid}",
                         scope=f"user:{user}", actor={"user_id": user})
    return svc.start([_node("t1")], ctx, owner_user_id=user, meta=meta)


def test_list_personal_only_for_owner(tmp_path):
    svc = _svc(tmp_path)
    _start(svc, "m-a", "u1")
    _start(svc, "m-b", "u2")
    mine = svc.list_missions(owner_user_id="u1", project_ids=[])
    assert [i["mission_id"] for i in mine["items"]] == ["m-a"]
    other = svc.list_missions(owner_user_id="u2", project_ids=[])
    assert [i["mission_id"] for i in other["items"]] == ["m-b"]


def test_snapshot_projects_task_plan_and_task_detail_is_scoped(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    ctx = MissionContext(
        mission_id="m-detail", run_id="r-m-detail", scope="user:u1",
        actor={"user_id": "u1"},
        limits=ExecutionLimits(max_concurrency=3, max_attempts_per_task=2))
    svc.start([_node("t1")], ctx, owner_user_id="u1")
    task = svc.status("m-detail")["tasks"][0]
    assert task["objective"] == "do t1"
    assert task["capability_ref"] is None
    assert task["job_id"] == "job-1"
    assert svc.status("m-detail")["limits"] == {
        "max_concurrency": 3, "max_attempts_per_task": 2,
    }

    runtime.jobs["job-1"] = {
        "state": "succeeded", "attempts": 2, "max_attempts": 4,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:01:00Z",
        "stage": "complete", "progress": 1,
        "result": {"answer": "done"}, "error": None,
    }
    detail = svc.task_detail("m-detail", "t1")
    assert detail is not None
    assert detail["attempts"] == 2
    assert detail["output"] == {"answer": "done"}
    assert svc.task_detail("m-detail", "missing") is None
    svc.close()


def test_list_project_missions_by_authorized_ids(tmp_path):
    svc = _svc(tmp_path)
    _start(svc, "m-p", "owner1",
           meta={"title": "Proj mission", "objective": "obj",
                 "project_id": "p1", "scope_type": "project",
                 "owner_user_id": "owner1", "created_by": "admin1"})
    _start(svc, "m-q", "owner2",
           meta={"project_id": "p2", "scope_type": "project"})
    res = svc.list_missions(owner_user_id="admin1", project_ids=["p1"])
    ids = [i["mission_id"] for i in res["items"]]
    assert ids == ["m-p"]
    item = res["items"][0]
    assert item["title"] == "Proj mission"
    assert item["project_id"] == "p1"
    assert item["created_by"] == "admin1"
    assert item["scope_type"] == "project"
    # a different authorized project set sees only its own project mission
    res2 = svc.list_missions(owner_user_id="owner2", project_ids=["p2"])
    assert {i["mission_id"] for i in res2["items"]} == {"m-q"}
    # p1 mission stays invisible without p1 access
    res3 = svc.list_missions(owner_user_id="owner2", project_ids=["p2"])
    assert "m-p" not in {i["mission_id"] for i in res3["items"]}


def test_list_state_filter_and_task_counts(tmp_path):
    svc = _svc(tmp_path)
    _start(svc, "m-1", "u1")
    _start(svc, "m-2", "u1")
    res = svc.list_missions(owner_user_id="u1", project_ids=[], limit=10)
    assert len(res["items"]) == 2
    for it in res["items"]:
        assert sum(it["task_counts"].values()) == 1
    res_failed = svc.list_missions(owner_user_id="u1", project_ids=[],
                                   state="failed")
    assert res_failed["items"] == []


def test_legacy_mission_without_metadata_stays_readable(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    # simulate a pre-Prompt-10 DB: create old-shaped table directly
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE v5_missions (mission_id TEXT PRIMARY KEY, run_id TEXT,"
        " scope TEXT, actor TEXT, state TEXT, context_json TEXT,"
        " plan_json TEXT, created_at TEXT, updated_at TEXT,"
        " cancel_requested INTEGER DEFAULT 0, orchestration_json TEXT)")
    conn.execute(
        "CREATE TABLE v5_mission_tasks (mission_id TEXT, task_id TEXT,"
        " job_id TEXT, fingerprint TEXT, kind TEXT, node_json TEXT,"
        " state TEXT, updated_at TEXT,"
        " PRIMARY KEY (mission_id, task_id))")
    import json
    conn.execute(
        "INSERT INTO v5_missions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("old-1", "r1", "user:u9", "{'user_id': 'u9'}", "succeeded",
         json.dumps({"mission_id": "old-1", "run_id": "r1",
                     "scope": "user:u9", "actor": {"user_id": "u9"}}),
         "[]", "2026-01-01", "2026-01-01", 0, None))
    conn.commit(); conn.close()
    svc = MissionExecutionService(path, _FakeRuntime())
    snap = svc.status("old-1")
    assert snap["mission_id"] == "old-1"
    assert snap["scope_type"] == "personal"
    mine = svc.list_missions(owner_user_id="u9", project_ids=[])
    assert [i["mission_id"] for i in mine["items"]] == ["old-1"]
    # migration replay is idempotent
    svc2 = MissionExecutionService(path, _FakeRuntime())
    assert svc2.status("old-1")["mission_id"] == "old-1"
    svc.close(); svc2.close()


def test_include_all_admin_listing(tmp_path):
    svc = _svc(tmp_path)
    _start(svc, "m-a", "u1")
    _start(svc, "m-b", "u2")
    res = svc.list_missions(owner_user_id=None, project_ids=None,
                            include_all=True)
    assert len(res["items"]) == 2


def test_pagination_with_many_unrelated_legacy_rows(tmp_path):
    """Prompt 10.1: >50 invisible legacy rows must not break paging."""
    import json
    path = tmp_path / "paged.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE v5_missions (mission_id TEXT PRIMARY KEY, run_id TEXT,"
        " scope TEXT, actor TEXT, state TEXT, context_json TEXT,"
        " plan_json TEXT, created_at TEXT, updated_at TEXT,"
        " cancel_requested INTEGER DEFAULT 0, orchestration_json TEXT)")
    conn.execute(
        "CREATE TABLE v5_mission_tasks (mission_id TEXT, task_id TEXT,"
        " job_id TEXT, fingerprint TEXT, kind TEXT, node_json TEXT,"
        " state TEXT, updated_at TEXT,"
        " PRIMARY KEY (mission_id, task_id))")
    # interleave: legacy rows for OTHER users older/newer than ours
    rows = []
    for i in range(120):
        uid = "other" if i % 2 == 0 else "u1"
        mid = f"leg-{i:03d}"
        rows.append((mid, f"r-{i}", f"user:{uid}", str(uid),
                     "succeeded",
                     json.dumps({"actor": {"user_id": uid}}), "[]",
                     f"2026-01-{(i % 28) + 1:02d}T00:{i % 60:02d}:00",
                     "2026-01-01", 0, None))
    conn.executemany(
        "INSERT INTO v5_missions VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit(); conn.close()

    svc = MissionExecutionService(path, _FakeRuntime())
    # collect every page; u1 owns the odd-indexed legacy rows (60 of them)
    seen, cursor = [], 0
    for _ in range(20):
        res = svc.list_missions(owner_user_id="u1", project_ids=[],
                                limit=25, offset=cursor)
        seen.extend(i["mission_id"] for i in res["items"])
        if not res["has_more"]:
            break
        cursor += 25
    expected = {f"leg-{i:03d}" for i in range(120) if i % 2 == 1}
    assert set(seen) == expected
    assert len(seen) == len(expected) == 60
    assert len(set(seen)) == len(seen)  # no duplicates across pages
    svc.close()


def test_list_missions_bounded_batches(tmp_path):
    """Prompt 10.2: candidates stream in bounded batches; paging stops
    early once the page + has_more lookahead is known."""
    import json
    path = tmp_path / "batches.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE v5_missions (mission_id TEXT PRIMARY KEY, run_id TEXT,"
        " scope TEXT, actor TEXT, state TEXT, context_json TEXT,"
        " plan_json TEXT, created_at TEXT, updated_at TEXT,"
        " cancel_requested INTEGER DEFAULT 0, orchestration_json TEXT)")
    conn.execute(
        "CREATE TABLE v5_mission_tasks (mission_id TEXT, task_id TEXT,"
        " job_id TEXT, fingerprint TEXT, kind TEXT, node_json TEXT,"
        " state TEXT, updated_at TEXT,"
        " PRIMARY KEY (mission_id, task_id))")
    rows = []
    for i in range(60):
        uid = "other" if i % 3 == 0 else "u1"
        rows.append((f"b-{i:03d}", f"r-{i}", f"user:{uid}", str(uid),
                     "succeeded",
                     json.dumps({"actor": {"user_id": uid}}), "[]",
                     f"2026-02-{(i % 28) + 1:02d}T00:{i % 60:02d}:00",
                     "2026-02-01", 0, None))
    conn.executemany(
        "INSERT INTO v5_missions VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit(); conn.close()

    svc = MissionExecutionService(path, _FakeRuntime())
    svc._list_batch_size = 7  # force many batches over 60 candidates
    batches_seen = []
    orig = svc._iter_mission_batches

    def spy(sql, args):
        for b in orig(sql, args):
            batches_seen.append(len(b))
            yield b

    svc._iter_mission_batches = spy

    # page 1: limit 10 -> needs 10 visible + 1 lookahead; u1 owns ~40 of
    # 60 rows so early batches suffice — must NOT scan all 60
    res1 = svc.list_missions(owner_user_id="u1", project_ids=[], limit=10)
    assert len(res1["items"]) == 10
    assert res1["has_more"] is True
    first_page_ids = [i["mission_id"] for i in res1["items"]]
    rows_fetched = sum(batches_seen)
    assert rows_fetched < 60, "must stop before scanning whole table"
    assert all(n <= 7 for n in batches_seen)

    # page 2 via offset: no dupes, deterministic continuation
    batches_seen.clear()
    res2 = svc.list_missions(owner_user_id="u1", project_ids=[],
                             limit=10, offset=10)
    ids2 = [i["mission_id"] for i in res2["items"]]
    assert not set(ids2) & set(first_page_ids)
    assert res2["has_more"] is True

    # drain remaining pages; every authorized row exactly once
    seen = list(first_page_ids) + ids2
    off = 20
    while True:
        r = svc.list_missions(owner_user_id="u1", project_ids=[],
                              limit=25, offset=off)
        seen.extend(i["mission_id"] for i in r["items"])
        if not r["has_more"]:
            break
        off += 25
    expected = {f"b-{i:03d}" for i in range(60) if i % 3 != 0}
    assert set(seen) == expected and len(seen) == len(set(seen))
    # foreign rows never surfaced
    assert all(not m.startswith("b-") or int(m[2:]) % 3 != 0
               for m in seen)
    svc.close()


def test_failed_task_surfaces_job_error(tmp_path):
    """Plan 13: job failure detail persists on the task row and appears
    in the mission snapshot — honest failure visibility, not just state."""
    class FailRuntime(_FakeRuntime):
        def submit(self, sub):
            self._n += 1
            jid = f"job-{self._n}"
            self.jobs[jid] = {"state": "failed",
                              "error": "agent exploded"}
            return jid

    svc = MissionExecutionService(tmp_path / "m.sqlite3", FailRuntime())
    _start(svc, "m-f", "u1")
    svc.advance("m-f")          # dispatch t1 -> job fails
    svc.advance("m-f")          # sync job state -> task failed + error
    snap = svc.status("m-f")
    t = snap["tasks"][0]
    assert t["state"] == "failed"
    assert t["last_error"] == "agent exploded"
    svc.close()


def test_last_error_survives_legacy_db(tmp_path):
    """Additive migration: pre-Plan-13 task tables gain last_error."""
    import sqlite3
    path = tmp_path / "legacy2.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE v5_missions (mission_id TEXT PRIMARY KEY, run_id TEXT,"
        " scope TEXT, actor TEXT, state TEXT, context_json TEXT,"
        " plan_json TEXT, created_at TEXT, updated_at TEXT,"
        " cancel_requested INTEGER DEFAULT 0, orchestration_json TEXT)")
    conn.execute(
        "CREATE TABLE v5_mission_tasks (mission_id TEXT, task_id TEXT,"
        " job_id TEXT, fingerprint TEXT, kind TEXT, node_json TEXT,"
        " state TEXT, updated_at TEXT, PRIMARY KEY (mission_id, task_id))")
    conn.execute(
        "INSERT INTO v5_missions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("old-2", "r2", "user:u9", "{}", "running", "{}", "[]",
         "2026-01-01", "2026-01-01", 0, None))
    conn.commit(); conn.close()
    svc = MissionExecutionService(path, _FakeRuntime())
    snap = svc.status("old-2")
    assert snap["mission_id"] == "old-2"
    svc.close()
