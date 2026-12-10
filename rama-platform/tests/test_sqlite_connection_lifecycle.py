"""Regression coverage for short-lived SQLite connection ownership."""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest


class _TrackedConnection(sqlite3.Connection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.was_closed = False

    def close(self):
        self.was_closed = True
        super().close()


def test_short_lived_store_connections_close_on_success_and_error(
        tmp_path, monkeypatch):
    real_connect = sqlite3.connect
    opened: list[_TrackedConnection] = []

    def tracked_connect(*args, **kwargs):
        kwargs["factory"] = _TrackedConnection
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(sqlite3, "connect", tracked_connect)

    from rama_server.aib.telemetry import DashboardStore
    from rama_server.rag.embeddings import EmbeddingStore
    from rama_server.routers.v5_assets import _asset_visible
    from rama_server.v4.agents.manifest import AgentManifestStore
    from rama_server.v4.agents.runtime import AgentRunStore
    from rama_server.v4.analysis.queries import SavedAnalysis, SavedAnalysisStore
    from rama_server.v5.artifact_store import ArtifactStore
    from rama_server.v5.assets import AssetStore
    from rama_server.v5.intake.store import IntakeStore

    assets = AssetStore(tmp_path / "assets")
    assets.recent()
    request = SimpleNamespace(app=SimpleNamespace(
        state=SimpleNamespace(index=object())))
    principal = SimpleNamespace(user_id="user-1")
    assert not _asset_visible(request, principal, assets, "missing-asset")
    with pytest.raises(RuntimeError, match="intentional test failure"):
        with assets._connection():
            raise RuntimeError("intentional test failure")

    embeddings = EmbeddingStore(tmp_path / "embeddings")
    embeddings.set("local", [(1, "doc-1", [0.1, 0.2])], "test-model")
    assert embeddings.vectors("local", "test-model")
    assert embeddings.present("local", [1], "test-model") == {1}
    assert embeddings.counts_by_document("local") == {"doc-1": 1}
    assert embeddings.total("test-model") == 1
    embeddings.delete_rowids("local", [1])

    artifacts = ArtifactStore(tmp_path / "artifacts")
    artifacts.upsert({"title": "Connection test", "content": "ok"}, "user-1")
    assert len(artifacts.list("user-1")) == 1

    intake = IntakeStore(tmp_path / "intake")
    assert intake.list_sources() == []

    telemetry = DashboardStore(tmp_path / "telemetry.sqlite3")
    assert telemetry.metrics() == []

    manifests = AgentManifestStore(tmp_path / "manifests.sqlite3")
    assert manifests.get("missing-agent") is None
    runs = AgentRunStore(tmp_path / "runs.sqlite3")
    assert runs.get_run("missing-run") is None

    saved = SavedAnalysisStore(tmp_path / "saved-analysis.sqlite3")
    saved.save(SavedAnalysis(name="Test", template="summary"))
    assert len(saved.list()) == 1

    assert opened, "the test should exercise SQLite connections"
    assert all(conn.was_closed for conn in opened), (
        f"{sum(not conn.was_closed for conn in opened)} SQLite connection(s) "
        "were left open"
    )
