"""Service-level tests for intake extras: rename, list filter, archive,
snapshot-scoped content, api-kind fetchability.

These exercise SourceIntakeService directly (no HTTP/flags) so they run
in any environment — the v5_wp13 HTTP suite is flag-gated.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from rama_server.v5.intake.service import IntakeError, SourceIntakeService


def _svc(tmp_path: Path) -> SourceIntakeService:
    return SourceIntakeService(SimpleNamespace(data_root=tmp_path))


def _principal(uid: str = "u1"):
    return SimpleNamespace(user_id=uid, is_admin=False)


def _register(svc, name="Src", uri="api://x", kind="api"):
    return svc.register(kind=kind, uri=uri, name=name,
                        visibility="private", principal=_principal())


def test_phase_and_list_filter(tmp_path):
    svc = _svc(tmp_path)
    _register(svc, "Alpha Report", "api://a")
    _register(svc, "Beta Notes", "api://b")
    rows = svc.list(_principal())
    assert len(rows) == 2
    assert all(r["phase"] == "registered" for r in rows)
    assert [r["name"] for r in svc.list(_principal(), q="alpha")] == \
        ["Alpha Report"]
    assert [r["name"] for r in svc.list(_principal(), q="api://b")] == \
        ["Beta Notes"]
    assert svc.list(_principal(), q="nomatch") == []


def test_rename_owner_only(tmp_path):
    svc = _svc(tmp_path)
    src = _register(svc, "Old Name")
    out = svc.rename(src["source_id"], _principal(), "New Name")
    assert out["name"] == "New Name"
    assert out["uri"] == "api://x"  # uri immutable
    with pytest.raises(IntakeError) as ei:
        svc.rename(src["source_id"], _principal("u2"), "Hijack")
    assert ei.value.status_code == 404
    with pytest.raises(IntakeError):
        svc.rename(src["source_id"], _principal(), "   ")


def test_archive_hides_and_restores_status(tmp_path):
    svc = _svc(tmp_path)
    src = _register(svc)
    svc.store.update_source(src["source_id"], status="indexed",
                            document_id="doc_1")
    svc.set_archived(src["source_id"], _principal(), True)
    assert svc.list(_principal()) == []
    arch = svc.list(_principal(), include_archived=True)
    assert len(arch) == 1 and arch[0]["status"] == "archived"
    assert arch[0]["phase"] == "archived"
    restored = svc.set_archived(src["source_id"], _principal(), False)
    assert restored["status"] == "indexed"  # prior status preserved
    assert len(svc.list(_principal())) == 1


def test_snapshot_scoped_content(tmp_path):
    svc = _svc(tmp_path)
    # Insert a local_doc source + snapshot directly (bypasses fetch path).
    src = svc.store.insert_source({
        "source_id": "src_test1", "kind": "local_doc", "uri": "local://a.txt",
        "name": "a.txt", "owner_id": "u1", "visibility": "private",
        "status": "captured", "version": 1, "origin_meta": "{}",
        "content_hash": None, "fetched_at": None, "snapshot_count": 1,
        "collection_id": None, "document_id": None, "last_error": None,
        "created_at": "2026-01-01T00:00:00Z", "created_by": "u1",
        "updated_at": "2026-01-01T00:00:00Z"})
    payload = tmp_path / "intake" / "snapshots" / "src_test1" / "a.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("hello snapshot world\nsecond line\n")
    snap = svc.store.insert_snapshot({
        "snapshot_id": "snap_a", "source_id": "src_test1", "version": 1,
        "content_hash": "abc", "bytes": payload.stat().st_size,
        "rel_path": payload.relative_to(tmp_path).as_posix(),
        "method": "file_copy", "content_type": None,
        "fetched_at": "2026-01-01T00:00:00Z", "meta": {}})
    out = svc.content("src_test1", _principal(), snapshot_id="snap_a")
    assert out["status"] in ("complete", "truncated")
    assert "hello snapshot world" in out["text"]
    assert out["snapshot"]["snapshot_id"] == "snap_a"
    # wrong-source snapshot id -> 404
    with pytest.raises(IntakeError) as ei:
        svc.content("src_test1", _principal(), snapshot_id="snap_other")
    assert ei.value.status_code == 404
    assert src["source_id"] == "src_test1"


def test_api_kind_non_http_stays_unsupported(tmp_path):
    svc = _svc(tmp_path)
    src = _register(svc, "Opaque", "api://internal/thing", kind="api")
    out = svc.content(src["source_id"], _principal())
    assert out["status"] == "unsupported"
    b = svc.browse(src["source_id"], _principal())
    assert b["ok"] is False and b.get("status") == "unsupported"
