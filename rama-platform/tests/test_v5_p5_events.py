"""Part-5 deep adoption — ``v5.*`` domain events from all V5 surfaces.

Every V5 lifecycle transition now emits a ``v5.<domain>_<verb>`` row into
``v4_domain_events`` (via ``rama_server.v5.events.emit_event`` →
``v4.events.emit``), which ``GET /api/v5/activity`` aggregates. These
tests assert emission on each transition AND visibility in the activity
feed. Emission is best-effort/read-only — no lifecycle behavior changes.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.context.service import ContextService
from rama_server.v5.eng import patches as eng_patches
from rama_server.v5.intake.service import SourceIntakeService


# ----------------------------------------------------------------- helpers

def _settings(tmp_path: Path, v5: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": v5 or {}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _event_types(db_path: Path) -> list[str]:
    """All ``v5.*`` event_type rows in a store's ``v4_domain_events``."""
    conn = sqlite3.connect(db_path)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(v4_domain_events)")}
        if "event_type" not in cols:
            return []
        return [r[0] for r in conn.execute(
            "SELECT event_type FROM v4_domain_events "
            "WHERE event_type LIKE 'v5.%' ORDER BY occurred_at, rowid")]
    finally:
        conn.close()


def _event_rows(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(v4_domain_events)")}
        if "event_type" not in cols:
            return []
        return [dict(r) for r in conn.execute(
            "SELECT * FROM v4_domain_events WHERE event_type LIKE 'v5.%'")]
    finally:
        conn.close()


def _principal(user_id: str = "u1", is_admin: bool = False):
    return SimpleNamespace(user_id=user_id, is_admin=is_admin)


# ------------------------------------------------------------- intake ----

def test_intake_source_created_event(tmp_path):
    settings = _settings(tmp_path)
    svc = SourceIntakeService(settings)
    doc = tmp_path / "data" / "inbox" / "note.txt"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("intake event probe")

    rec = svc.register(kind="local_doc", uri=str(doc), name="note",
                       visibility="private", principal=_principal("alice"))

    rows = _event_rows(settings.data_root / "v5_intake.sqlite3")
    created = [r for r in rows
               if r["event_type"] == "v5.intake_source.created"]
    assert len(created) == 1
    assert created[0]["object_type"] == "v5_intake_source"
    assert created[0]["object_id"] == rec["source_id"]
    actor = json.loads(created[0]["actor_json"])
    assert actor["user_id"] == "alice"


def _indexed_source(tmp_path, settings, svc):
    """Register + capture a local_doc source and fake an imported doc id."""
    doc = tmp_path / "data" / "inbox" / "idx.txt"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("index me please")
    rec = svc.register(kind="local_doc", uri=str(doc), name="idx",
                       visibility="private", principal=_principal("bob"))
    svc.capture(rec["source_id"], _principal("bob"))
    svc.store.update_source(rec["source_id"], document_id="doc-1",
                            collection_id="col-1")
    return rec["source_id"]


def _fake_index(status="pending"):
    return SimpleNamespace(
        get_document=lambda did: {"document_id": did,
                                  "collection_id": "col-1",
                                  "status": status})


def test_intake_source_indexed_event(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    svc = SourceIntakeService(settings)
    sid = _indexed_source(tmp_path, settings, svc)

    async def fake_ingest(*a, **k):
        return {"status": "ready", "chunks": 3}
    monkeypatch.setattr("rama_server.rag.ingest.ingest_path", fake_ingest)

    out = asyncio.run(svc.index_source(
        sid, _principal("bob"), _fake_index(),
        models=None, embedding_model="echo"))
    assert out["source"]["status"] == "indexed"

    types = _event_types(settings.data_root / "v5_intake.sqlite3")
    assert "v5.intake_source.indexed" in types
    rows = [r for r in _event_rows(settings.data_root / "v5_intake.sqlite3")
            if r["event_type"] == "v5.intake_source.indexed"]
    assert rows[0]["object_id"] == sid
    payload = json.loads(rows[0]["payload_json"])
    assert payload["document_id"] == "doc-1"


def test_intake_source_failed_event(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    svc = SourceIntakeService(settings)
    sid = _indexed_source(tmp_path, settings, svc)

    async def bad_ingest(*a, **k):
        return {"status": "error", "error": "parse exploded"}
    monkeypatch.setattr("rama_server.rag.ingest.ingest_path", bad_ingest)

    out = asyncio.run(svc.index_source(
        sid, _principal("bob"), _fake_index(),
        models=None, embedding_model="echo"))
    assert out["source"]["status"] == "failed"

    types = _event_types(settings.data_root / "v5_intake.sqlite3")
    assert "v5.intake_source.failed" in types


def test_intake_source_failed_event_on_ingest_raise(tmp_path,
                                                          monkeypatch):
    settings = _settings(tmp_path)
    svc = SourceIntakeService(settings)
    sid = _indexed_source(tmp_path, settings, svc)

    async def boom(*a, **k):
        raise RuntimeError("ingest died")
    monkeypatch.setattr("rama_server.rag.ingest.ingest_path", boom)

    with pytest.raises(RuntimeError):
        asyncio.run(svc.index_source(
            sid, _principal("bob"), _fake_index(),
            models=None, embedding_model="echo"))

    types = _event_types(settings.data_root / "v5_intake.sqlite3")
    assert "v5.intake_source.failed" in types


# ------------------------------------------------------------- context ---

def _ctx_actor(uid="carol"):
    return {"user_id": uid, "role": "editor", "org_id": None,
            "project_id": None, "session_id": None,
            "conversation_id": None}


def test_context_item_lifecycle_events(tmp_path):
    svc = ContextService(tmp_path / "v5_context.sqlite3")
    actor = _ctx_actor()

    # proposed item (system source → proposal gate) for confirm/reject
    proposed = svc.create(actor, "likes dark mode", kind="explicit_preference",
                          source="system_observation")
    assert proposed["status"] == "proposed"
    # direct-active item for dispute
    active = svc.create(actor, "works at acme", kind="fact",
                        source="user_statement")

    svc.confirm(actor, proposed["context_id"])
    svc.reject(actor, active["context_id"])
    disputed = svc.create(actor, "prefers tea", kind="explicit_preference",
                          source="user_statement")
    svc.dispute(actor, disputed["context_id"])

    rows = _event_rows(tmp_path / "v5_context.sqlite3")
    types = [r["event_type"] for r in rows]
    for expected in ("v5.context_item.created",
                     "v5.context_item.confirmed",
                     "v5.context_item.rejected",
                     "v5.context_item.disputed"):
        assert expected in types, types

    created = [r for r in rows
               if r["event_type"] == "v5.context_item.created"]
    assert len(created) == 3
    assert all(r["object_type"] == "v5_context_item" for r in created)
    actor_json = json.loads(created[0]["actor_json"])
    assert actor_json["user_id"] == "carol"

    confirmed = [r for r in rows
                 if r["event_type"] == "v5.context_item.confirmed"]
    assert confirmed[0]["object_id"] == proposed["context_id"]
    payload = json.loads(confirmed[0]["payload_json"])
    assert payload["to"] == "active"


# ----------------------------------------------------------------- eng ---

def _git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo,
                   check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    (repo / "a.txt").write_text("one\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
    return repo


def _eng_store(tmp_path: Path) -> eng_patches.PatchStore:
    return eng_patches.PatchStore(
        tmp_path / "v5_eng.sqlite3",
        allowed_roots=[tmp_path])


def _ok_runner(repo_path: str, diff: str):
    return {"ok": True, "stage": "apply", "error": None}


def _fake_approvals():
    return SimpleNamespace(
        create=lambda *a, **k: {"id": "appr-1"},
        validate_for_execution=lambda *a, **k: None)


def test_eng_patch_lifecycle_events(tmp_path):
    repo = _git_repo(tmp_path)
    store = _eng_store(tmp_path)
    diff = ("diff --git a/a.txt b/a.txt\n"
            "--- a/a.txt\n+++ b/a.txt\n"
            "@@ -1 +1 @@\n-one\n+two\n")

    registered = store.register_repo("owner1", str(repo), name="repo")
    patch = store.create_patch(
        "owner1", registered["id"], files_changed=["a.txt"], diff=diff,
        rationale="bump")
    store.submit_for_review(patch["id"], "owner1")
    # independent review (admin reviewer — patch is private to owner)
    store.decide_review(patch["id"], "reviewer-admin", True,
                        is_admin=True)
    store.request_apply(patch["id"], "owner1",
                        approvals=_fake_approvals(), v4_principal=None)
    applied = store.apply(patch["id"], "owner1",
                          approvals=_fake_approvals(), v4_principal=None,
                          runner=_ok_runner)
    assert applied["apply_state"] == "applied"

    types = _event_types(tmp_path / "v5_eng.sqlite3")
    assert "v5.eng_patch.proposed" in types
    assert "v5.eng_patch.applied" in types

    rows = _event_rows(tmp_path / "v5_eng.sqlite3")
    applied_ev = [r for r in rows
                  if r["event_type"] == "v5.eng_patch.applied"]
    assert applied_ev[0]["object_id"] == patch["id"]
    assert json.loads(applied_ev[0]["actor_json"])["user_id"] == "owner1"


def test_eng_patch_promoted_event(tmp_path):
    repo = _git_repo(tmp_path)
    store = _eng_store(tmp_path)
    diff = ("diff --git a/a.txt b/a.txt\n"
            "--- a/a.txt\n+++ b/a.txt\n"
            "@@ -1 +1 @@\n-one\n+two\n")

    registered = store.register_repo("owner1", str(repo), name="repo")
    patch = store.create_patch(
        "owner1", registered["id"], files_changed=["a.txt"], diff=diff)
    store.submit_for_review(patch["id"], "owner1")
    store.decide_review(patch["id"], "reviewer-admin", True, is_admin=True)

    # Drive the row into the promote_pending state the isolated flow
    # reaches after a verified apply (verified_tree hash-bound payload).
    payload = store.promote_payload(patch)
    with store._lock:  # noqa: SLF001 - test-only state setup
        store.conn.execute(
            "UPDATE eng_patches SET state='approved', apply_state="
            "'promote_pending', promote_approval_id='appr-p',"
            " promote_payload_json=?, verified_tree='tree-abc',"
            " updated_at=? WHERE id=?",
            (json.dumps(payload), eng_patches._utcnow(), patch["id"]))
        store.conn.commit()

    out = store.promote(patch["id"], "owner1",
                        approvals=_fake_approvals(), v4_principal=None,
                        runner=_ok_runner)
    assert out["apply_state"] == "applied"

    types = _event_types(tmp_path / "v5_eng.sqlite3")
    assert "v5.eng_patch.promoted" in types
    rows = [r for r in _event_rows(tmp_path / "v5_eng.sqlite3")
            if r["event_type"] == "v5.eng_patch.promoted"]
    assert rows[0]["object_id"] == patch["id"]
    assert json.loads(rows[0]["payload_json"])["verified_tree"] == "tree-abc"


# ------------------------------------------------------------- compute ---

def test_compute_run_events(tmp_path):
    from rama_server.v5.compute import (
        ComputeService, build_job)

    data = tmp_path / "data"
    data.mkdir()
    csv = data / "t.csv"
    csv.write_text("a,b\n1,2\n3,4\n")
    events_db = tmp_path / "events.sqlite3"
    svc = ComputeService(results_dir=data / "v5_compute",
                         allowed_roots=[data], event_target=events_db)

    ok_job = build_job("job_ok", [str(csv)], "describe", owner_id="dan")
    res = svc.submit(ok_job)
    assert res.status.value == "succeeded"

    bad_job = build_job("job_bad", [str(tmp_path / "outside.csv")],
                        "describe", owner_id="dan")
    res2 = svc.submit(bad_job)
    assert res2.status.value == "failed"

    rows = _event_rows(events_db)
    types = [r["event_type"] for r in rows]
    assert "v5.compute_run.submitted" in types
    assert "v5.compute_run.succeeded" in types
    assert "v5.compute_run.failed" in types

    succeeded = [r for r in rows
                 if r["event_type"] == "v5.compute_run.succeeded"]
    assert succeeded[0]["object_id"] == "job_ok"
    assert json.loads(succeeded[0]["actor_json"])["user_id"] == "dan"


def test_compute_run_failed_event_on_raise(tmp_path):
    from rama_server.v5.compute import (
        ComputeService, TransformationSpec)
    from rama_server.v5.compute.contracts import ComputationJob, InputRef

    data = tmp_path / "data"
    data.mkdir()
    events_db = tmp_path / "events.sqlite3"
    svc = ComputeService(results_dir=data / "v5_compute",
                         allowed_roots=[data], event_target=events_db)

    # Forge a job whose code_hash does not match its spec — the executor
    # raises ComputeError before producing a result.
    spec = TransformationSpec(op="describe", args={})
    bad = ComputationJob(
        job_id="job_badhash", owner_id="dan",
        input_refs=[InputRef(uri=str(data / "t.csv"))],
        transformation_spec=spec, params={}, code_hash="0" * 64)
    with pytest.raises(Exception):
        svc.submit(bad)

    types = _event_types(events_db)
    assert "v5.compute_run.submitted" in types
    assert "v5.compute_run.failed" in types


# ------------------------------------------------- activity feed ---------

def test_events_appear_in_activity_feed(tmp_path):
    """End-to-end: context create via API → domain_event in /api/v5/activity."""
    settings = _settings(tmp_path, {
        "resource_contracts_v1": True,
        "context_memory_v1": True,
        "activity_v1": True,
        "source_intake_v1": True,
    })
    with TestClient(create_app(settings,
                               frontend_dist=tmp_path / "nodist")) as c:
        u = register(c, "feeduser")
        uid = u.data["user_id"]

        r = u.req("POST", "/api/v5/context/items", json={
            "content": "prefers concise answers",
            "kind": "explicit_preference", "scope": "user",
            "source": "user_statement"})
        assert r.status_code == 201, r.text

        r = u.req("POST", "/api/v5/intake/sources", json={
            "kind": "api", "uri": "https://api.example.com/feed",
            "visibility": "private"})
        assert r.status_code == 201, r.text

        feed = u.req("GET", "/api/v5/activity",
                     params={"source": "domain_event"})
        assert feed.status_code == 200, feed.text
        items = feed.json()["items"]
        types = {i["type"] for i in items}
        assert "v5.context_item.created" in types
        assert "v5.intake_source.created" in types
        ctx = next(i for i in items
                   if i["type"] == "v5.context_item.created")
        assert ctx["actor"] == uid
        assert ctx["kind"] == "domain_event"
