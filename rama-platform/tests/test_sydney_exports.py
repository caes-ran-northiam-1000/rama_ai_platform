"""Export artifact lifecycle tests (sydney_export_artifacts).

Covers ``ExportArtifactService``: register/list/get, cross-user isolation,
TTL expiry transition (410-style), file+row cleanup, and audit events.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import rama_server.sydney.workspace.export.artifacts as artifacts_mod
from rama_server.sydney.workspace.export.artifacts import (
    ArtifactExpired,
    ArtifactNotFound,
    ExportArtifactService,
)
from rama_server.sydney.workspace.services.projects_service import ProjectService


@pytest.fixture
def env(tmp_path):
    projects = ProjectService(tmp_path / "sydney_projects.sqlite3")
    exports_root = tmp_path / "sydney_exports"
    exports_root.mkdir()
    events: list[dict] = []
    svc = ExportArtifactService(
        projects, exports_root=exports_root, ttl_days=7.0,
        audit=events.append)
    yield svc, projects, exports_root, events
    projects.close()


def _write_export(exports_root: Path, user_id: str, name: str,
                  content: bytes = b"hello export") -> Path:
    d = exports_root / user_id
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_bytes(content)
    return p


def test_register_list_get_roundtrip(env):
    svc, _, exports_root, events = env
    path = _write_export(exports_root, "alice", "chat.md")

    art = svc.register_artifact("alice", "chat.md", "md", path, bytes=12)
    assert art["status"] == "ready"
    assert art["name"] == "chat.md" and art["format"] == "md"
    assert art["bytes"] == 12 and art["user_id"] == "alice"
    assert art["url"] == "/api/sydney/workspace/exports/chat.md"
    assert art["expires_at"] > art["created_at"]

    # list shows it
    listed = svc.list_artifacts("alice")
    assert [a["name"] for a in listed] == ["chat.md"]

    # get returns it and stamps last_accessed_at
    got = svc.get_artifact("chat.md", "alice")
    assert got["id"] == art["id"] and got["last_accessed_at"]

    # audit sink saw register + download
    actions = [e["action"] for e in events]
    assert actions == ["register", "download"]
    assert all(e["user_id"] == "alice" for e in events)


def test_register_result_contract(env):
    """Accepts the {name,url,format,bytes,path} dict from export_chat."""
    svc, _, exports_root, _ = env
    path = _write_export(exports_root, "alice", "proj.zip", b"PK\x03\x04")
    result = {"name": "proj.zip", "url": "/api/sydney/workspace/exports/proj.zip",
              "format": "zip", "bytes": path.stat().st_size, "path": str(path)}
    art = svc.register_result("alice", result)
    assert art["name"] == "proj.zip" and art["format"] == "zip"
    assert art["bytes"] == path.stat().st_size


def test_cross_user_isolation(env):
    svc, _, exports_root, _ = env
    path = _write_export(exports_root, "alice", "secret.md")
    svc.register_artifact("alice", "secret.md", "md", path)

    # bob sees nothing and cannot fetch alice's artifact (404, not 403)
    assert svc.list_artifacts("bob") == []
    with pytest.raises(ArtifactNotFound):
        svc.get_artifact("secret.md", "bob")
    with pytest.raises(ArtifactNotFound):
        svc.delete_artifact("secret.md", "bob")
    # alice's file untouched
    assert path.is_file()


def test_missing_artifact_not_found(env):
    svc, _, _, _ = env
    with pytest.raises(ArtifactNotFound):
        svc.get_artifact("nope.md", "alice")


def test_expiry_transition_and_410(env):
    svc, _, exports_root, _ = env
    path = _write_export(exports_root, "alice", "old.md")
    # TTL of zero seconds -> already expired at registration edge; use a
    # negative ttl to guarantee expiry.
    art = svc.register_artifact(
        "alice", "old.md", "md", path, ttl=timedelta(seconds=-1))

    # list_artifacts lazily flips it and hides it by default
    assert svc.list_artifacts("alice") == []
    assert svc.list_artifacts("alice", include_expired=True)[0]["status"] == "expired"

    with pytest.raises(ArtifactExpired) as ei:
        svc.get_artifact("old.md", "alice")
    assert ei.value.artifact["status"] == "expired"
    assert ei.value.artifact["name"] == "old.md"


def test_expiry_via_clock(env):
    """Artifact registered 'now' expires once the clock passes expires_at."""
    svc, _, exports_root, _ = env
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    clock_state = {"now": base}
    svc._clock = lambda: clock_state["now"]  # noqa: SLF001 - test hook
    path = _write_export(exports_root, "alice", "ttl.md")
    art = svc.register_artifact("alice", "ttl.md", "md", path,
                                ttl=timedelta(hours=1))
    assert svc.get_artifact("ttl.md", "alice")["status"] == "ready"

    clock_state["now"] = base + timedelta(hours=2)
    with pytest.raises(ArtifactExpired):
        svc.get_artifact("ttl.md", "alice")


def test_cleanup_expired_deletes_file_and_row(env):
    svc, _, exports_root, _ = env
    path = _write_export(exports_root, "alice", "gone.md", b"x" * 10)
    svc.register_artifact("alice", "gone.md", "md", path,
                          ttl=timedelta(seconds=-1))
    assert path.is_file()

    result = svc.cleanup_expired()
    assert result["deleted"] == 1
    assert not path.exists()
    assert svc.list_artifacts("alice", include_expired=True) == []
    # row fully gone -> get is 404-style
    with pytest.raises(ArtifactNotFound):
        svc.get_artifact("gone.md", "alice")


def test_cleanup_keeps_ready_artifacts(env):
    svc, _, exports_root, _ = env
    path = _write_export(exports_root, "alice", "keep.md")
    svc.register_artifact("alice", "keep.md", "md", path)
    assert svc.cleanup_expired() == {"expired": 0, "deleted": 0}
    assert path.is_file()
    assert len(svc.list_artifacts("alice")) == 1


def test_delete_artifact_removes_file_and_row(env):
    svc, _, exports_root, events = env
    path = _write_export(exports_root, "alice", "del.md")
    svc.register_artifact("alice", "del.md", "md", path)

    out = svc.delete_artifact("del.md", "alice")
    assert out["status"] == "deleted" and out["file_removed"] is True
    assert not path.exists()
    assert svc.list_artifacts("alice", include_expired=True) == []
    assert "delete" in [e["action"] for e in events]


def test_name_traversal_is_sanitized(env):
    """Names are basenames only — no path escape via ../"""
    svc, _, exports_root, _ = env
    path = _write_export(exports_root, "alice", "safe.md")
    art = svc.register_artifact("alice", "../evil.md", "md", path)
    assert art["name"] == "evil.md"
    # lookups are basename-normalized too: "../evil.md" resolves to "evil.md"
    assert svc.get_artifact("../evil.md", "alice")["id"] == art["id"]
    # and a genuinely different traversal target is still not found
    with pytest.raises(ArtifactNotFound):
        svc.get_artifact("../../etc/passwd", "alice")


def _capture_obs(monkeypatch):
    """Replace the module-level observability emit with a recorder."""
    calls: list[dict] = []

    def _rec(level, event, **fields):
        calls.append({"level": level, "event": event, **fields})

    monkeypatch.setattr(artifacts_mod, "_obs_emit", _rec)
    return calls


def test_observability_emit_on_register(env, monkeypatch):
    svc, _, exports_root, _ = env
    calls = _capture_obs(monkeypatch)
    path = _write_export(exports_root, "alice", "chat.md")

    art = svc.register_artifact("alice", "chat.md", "md", path, bytes=12)

    reg = [c for c in calls if c["event"] == "sydney.export.registered"]
    assert len(reg) == 1
    ev = reg[0]
    assert ev["level"] == "info"
    assert ev["name"] == "chat.md" and ev["format"] == "md"
    assert ev["bytes"] == 12 and ev["artifact_id"] == art["id"]
    # user id is hashed, never emitted raw; no filesystem path leaks
    assert ev["user_id_hash"] == artifacts_mod._uid_hash("alice")
    assert "alice" not in {k: v for k, v in ev.items() if isinstance(v, str)}.values()
    assert "path" not in ev and "user_id" not in ev


def test_observability_emit_on_register_result(env, monkeypatch):
    """register_result funnels through register_artifact -> same emit."""
    svc, _, exports_root, _ = env
    calls = _capture_obs(monkeypatch)
    path = _write_export(exports_root, "alice", "proj.zip")
    svc.register_result("alice", {"name": "proj.zip", "format": "zip",
                                  "bytes": 4, "path": str(path)})
    assert [c["event"] for c in calls] == ["sydney.export.registered"]


def test_observability_emit_on_expired_get(env, monkeypatch):
    svc, _, exports_root, _ = env
    calls = _capture_obs(monkeypatch)
    path = _write_export(exports_root, "alice", "old.md")
    svc.register_artifact("alice", "old.md", "md", path,
                          ttl=timedelta(seconds=-1))
    calls.clear()

    with pytest.raises(ArtifactExpired):
        svc.get_artifact("old.md", "alice")

    exp = [c for c in calls if c["event"] == "sydney.export.expired"]
    assert len(exp) == 1 and exp[0]["level"] == "warning"
    assert exp[0]["name"] == "old.md"
    assert "path" not in exp[0] and "user_id" not in exp[0]


def test_observability_emit_on_delete(env, monkeypatch):
    svc, _, exports_root, _ = env
    calls = _capture_obs(monkeypatch)
    path = _write_export(exports_root, "alice", "del.md")
    svc.register_artifact("alice", "del.md", "md", path)
    calls.clear()

    svc.delete_artifact("del.md", "alice")

    dele = [c for c in calls if c["event"] == "sydney.export.deleted"]
    assert len(dele) == 1 and dele[0]["level"] == "info"
    assert dele[0]["name"] == "del.md" and dele[0]["file_removed"] is True


def test_observability_emit_on_cleanup_batch(env, monkeypatch):
    svc, _, exports_root, _ = env
    calls = _capture_obs(monkeypatch)
    path = _write_export(exports_root, "alice", "gone.md")
    svc.register_artifact("alice", "gone.md", "md", path,
                          ttl=timedelta(seconds=-1))
    calls.clear()

    result = svc.cleanup_expired()

    batch = [c for c in calls if c["event"] == "sydney.export.cleanup"]
    assert len(batch) == 1
    assert batch[0]["expired"] == result["expired"]
    assert batch[0]["deleted"] == result["deleted"] == 1


def test_observability_emit_failure_is_swallowed(env, monkeypatch):
    """A broken emit must never break the artifact flow."""
    svc, _, exports_root, _ = env

    def _boom(level, event, **fields):
        raise RuntimeError("telemetry down")

    monkeypatch.setattr(artifacts_mod, "_obs_emit", _boom)
    path = _write_export(exports_root, "alice", "chat.md")
    art = svc.register_artifact("alice", "chat.md", "md", path)
    assert svc.get_artifact("chat.md", "alice")["id"] == art["id"]
    assert svc.delete_artifact("chat.md", "alice")["status"] == "deleted"


def test_schema_migration_idempotent(tmp_path):
    """Re-opening an existing DB keeps the artifacts table (additive DDL)."""
    db = tmp_path / "p.sqlite3"
    p1 = ProjectService(db)
    p1.close()
    p2 = ProjectService(db)  # second init must not fail / drop data
    svc = ExportArtifactService(p2, exports_root=tmp_path / "exp")
    path = _write_export(tmp_path / "exp", "u", "a.md")
    svc.register_artifact("u", "a.md", "md", path)
    assert len(svc.list_artifacts("u")) == 1
    p2.close()
