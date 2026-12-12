"""V5 capability registry tests — ``/api/v5/capabilities`` + registry unit.

Covers: honest registry contents (only ready runtimes are ``available``;
rerank/browser are ``declared-only``), locality
resolved from ``backend.is_local`` transport truth (never provider names),
per-source aggregation (model path, V4 providers, compute ops, intake
connectors/sources), flag gating (404 while ``v5.capability_registry``
off), and auth.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.capabilities import (CapabilityKind, CapabilityStatus,
                                         build_capability_registry)
from rama_server.v5.capabilities.registry import (_locality_of)
from rama_server.v5.compute.ops import OPS
from rama_server.knowledge.connectors import CATALOG

from conftest import register


# ------------------------------------------------------------------ helpers

def _settings(tmp_path: Path, enabled: bool):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": {"capability_registry_v1": enabled,
                  # depends_on v5.resource_contracts — enable the dep or the
                  # flag resolves off (404).
                  "resource_contracts_v1": enabled}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _client(tmp_path: Path, enabled: bool = True) -> TestClient:
    app = create_app(_settings(tmp_path, enabled),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


class _FakeBackend:
    """Minimal backend stand-in exposing the is_local transport contract."""
    def __init__(self, is_local: bool):
        self.is_local = is_local


class _FakeManager:
    """ModelManager-shaped object: backend + embedder drive honesty."""
    def __init__(self, is_local: bool = True, embedder: bool = True):
        self.backend = _FakeBackend(is_local)
        self.embedder = _FakeBackend(is_local) if embedder else None

    @property
    def is_local(self) -> bool:
        return bool(getattr(self.backend, "is_local", False))


# ------------------------------------------------------------ unit: build

def test_registry_aggregates_all_sources():
    reg = build_capability_registry(manager=_FakeManager())
    ids = {s.id for s in reg.specs()}
    # model path
    assert "model.local-daemon.chat" in ids
    assert "model.local-daemon.embed" in ids
    # compute ops — exactly the allowlist, no more
    for op in OPS:
        assert f"compute.{op}" in ids
    assert not any(i.startswith("compute.") and i.split(".")[1] not in OPS
                   for i in ids)
    # intake connectors + source kinds
    for entry in CATALOG:
        assert f"connector.{entry['key']}" in ids
    assert {"intake.source.url", "intake.source.local_doc",
            "intake.source.api"} <= ids


def test_registry_contents_honest():
    reg = build_capability_registry(manager=_FakeManager())
    by_id = {s.id: s for s in reg.specs()}
    # implemented things are available
    assert by_id["model.local-daemon.chat"].status is CapabilityStatus.AVAILABLE
    assert by_id["compute.describe"].status is CapabilityStatus.AVAILABLE
    assert by_id["connector.local_folder"].status is CapabilityStatus.AVAILABLE
    assert by_id["intake.source.url"].status is CapabilityStatus.AVAILABLE
    # Media capability status follows actual local runtime readiness.
    from rama_server.v5.media import _engine_status
    media_status = _engine_status()
    assert by_id["provider.transcribe"].status is (
        CapabilityStatus.AVAILABLE if media_status["stt"]
        else CapabilityStatus.UNAVAILABLE)
    assert by_id["media.local.ocr"].status is (
        CapabilityStatus.AVAILABLE if media_status["ocr"]
        else CapabilityStatus.UNAVAILABLE)
    assert by_id["media.local.video-frames"].status is (
        CapabilityStatus.AVAILABLE if media_status["video_frames"]
        else CapabilityStatus.UNAVAILABLE)
    # Declared-only: no runtime behind these.
    for cid in ("provider.rerank", "session.browser"):
        assert by_id[cid].status is CapabilityStatus.DECLARED_ONLY, cid
    # disabled connector placeholder is declared-only, not available
    assert by_id["connector.webhook_out"].status is CapabilityStatus.DECLARED_ONLY
    # api intake kind has no fetch contract → declared-only
    assert by_id["intake.source.api"].status is CapabilityStatus.DECLARED_ONLY
    # nothing unavailable is marked available
    for s in reg.specs():
        if s.status is CapabilityStatus.DECLARED_ONLY:
            assert s.failure_modes == ("not_implemented",) or \
                "not_implemented" in s.failure_modes or \
                s.id in {"connector.webhook_out", "intake.source.api",
                         "session.browser"}


def test_embed_absent_without_embedder():
    """A manager with no embedder must NOT declare an embed capability —
    the adapter-level default {CHAT, EMBED} would be a lie."""
    reg = build_capability_registry(manager=_FakeManager(embedder=False))
    ids = {s.id for s in reg.specs()}
    assert "model.local-daemon.chat" in ids
    assert "model.local-daemon.embed" not in ids


def test_image_capability_requires_shared_explicit_profile_declaration():
    manager = _FakeManager()
    manager.profile = {"backend": "openai", "config": {"supports_images": True}}
    reg = build_capability_registry(manager=manager)
    image = reg.get("model.local-daemon.image")
    assert image.kind is CapabilityKind.IMAGE
    assert image.locality == "local"
    assert image.status is CapabilityStatus.AVAILABLE


def test_native_pdf_capability_follows_adapter_support_and_opt_out():
    manager = _FakeManager()
    manager.profile = {"backend": "anthropic", "config": {}}
    reg = build_capability_registry(manager=manager)
    document = reg.get("model.local-daemon.document-in")
    assert document.status is CapabilityStatus.AVAILABLE

    manager.profile = {
        "backend": "openai",
        "config": {"capabilities": ["document-in"]},
    }
    reg = build_capability_registry(manager=manager)
    document = reg.get("model.local-daemon.document-in")
    assert document.status is CapabilityStatus.DECLARED_ONLY

    manager.profile = {
        "backend": "anthropic",
        "config": {"supports_documents": False},
    }
    reg = build_capability_registry(manager=manager)
    assert "model.local-daemon.document-in" not in {
        spec.id for spec in reg.specs()
    }


def test_unintegrated_model_modalities_are_visible_but_not_marked_available():
    manager = _FakeManager()
    manager.profile = {
        "backend": "remote",
        "config": {"capabilities": [
            "audio-in", "audio-out", "video", "image-gen", "tool-use",
        ]},
    }
    reg = build_capability_registry(manager=manager)
    for kind in ("audio-in", "audio-out", "video", "image-gen", "tool-use"):
        spec = reg.get(f"model.local-daemon.{kind}")
        assert spec.kind.value == kind
        assert spec.status is CapabilityStatus.DECLARED_ONLY
        assert spec.failure_modes == ("adapter_not_integrated",)


def test_model_provider_health_is_reported_without_live_probe():
    reg = build_capability_registry(manager=_FakeManager())
    model = next(provider for provider in reg.providers()
                 if provider.name == "local-daemon")
    assert model.health == "not-probed"


def test_media_capabilities_degrade_when_local_engines_are_missing(monkeypatch):
    import rama_server.v5.media as media
    monkeypatch.setattr(media, "_engine_status", lambda: {
        "ocr": False, "stt": False, "video_frames": False,
    })
    reg = build_capability_registry(manager=_FakeManager())
    by_id = {spec.id: spec for spec in reg.specs()}
    for cap_id in ("media.local.ocr", "provider.transcribe",
                   "media.local.video-frames"):
        assert by_id[cap_id].status is CapabilityStatus.UNAVAILABLE
    provider_health = {provider.name: provider.health
                       for provider in reg.providers()}
    assert provider_health["local-tesseract"] == "unavailable"
    assert provider_health["local-whisper"] == "unavailable"
    assert provider_health["local-ffmpeg"] == "unavailable"


def test_media_capability_contracts_publish_runtime_limits():
    from rama_server.v5 import media

    reg = build_capability_registry(manager=_FakeManager())
    transcribe = reg.get("provider.transcribe").to_dict()
    video = reg.get("media.local.video-frames").to_dict()
    assert transcribe["inputs"][0]["max_bytes"] == media.MAX_UPLOAD_BYTES
    assert transcribe["inputs"][0]["max_duration_seconds"] == media.MAX_AUDIO_SECONDS
    assert ".wav" in transcribe["inputs"][0]["formats"]
    assert video["inputs"][0]["max_bytes"] == media.MAX_UPLOAD_BYTES
    assert video["inputs"][0]["max_duration_seconds"] == media.MAX_VIDEO_SECONDS
    assert video["inputs"][0]["max_frames"] == media.VIDEO_FRAME_COUNT


def test_locality_from_transport_truth():
    local = build_capability_registry(manager=_FakeManager(is_local=True))
    remote = build_capability_registry(manager=_FakeManager(is_local=False))
    chat_local = local.get("model.local-daemon.chat")
    chat_remote = remote.get("model.local-daemon.chat")
    assert chat_local.locality == "local"
    assert chat_remote.locality == "remote"
    # data-class ceiling follows locality: local → RESTRICTED, remote →
    # INTERNAL (restricted can never egress).
    from rama_server.v5.contracts import DataClass
    assert chat_local.data_class_ceiling is DataClass.RESTRICTED
    assert chat_remote.data_class_ceiling is DataClass.INTERNAL
    # compute is pure-local → RESTRICTED ceiling regardless
    assert local.get("compute.describe").data_class_ceiling is \
        DataClass.RESTRICTED


def test_gateway_adapter_locality_wins_over_name():
    """An adapter registered under a canonical-local name but backed by a
    remote transport must report remote — name heuristics are not truth."""
    from rama_server.v5.gateway import ModelManagerGatewayAdapter
    mgr = _FakeManager(is_local=False)   # remote-backed
    adapter = ModelManagerGatewayAdapter(mgr, name="local-daemon")
    reg = build_capability_registry(gateway=type(
        "GW", (), {"adapters": {"local-daemon": adapter}})())
    spec = reg.get("model.local-daemon.chat")
    assert spec.locality == "remote"
    assert spec.provider == "local-daemon"


def test_registered_reranker_is_available_in_shared_catalog():
    from rama_server.v5.contracts import ProviderCapability
    from rama_server.v5.gateway import ProviderGateway

    class Reranker:
        capabilities = {ProviderCapability.RERANK}
        locality = "local"

        async def rerank(self, query, documents, params=None):
            return documents

    gateway = ProviderGateway({"ranker": Reranker()},
                              local_registry={"ranker"})
    registry = build_capability_registry(gateway=gateway)
    capability = registry.get("model.ranker.rerank")
    assert capability.status is CapabilityStatus.AVAILABLE
    assert capability.data_class_ceiling.value == "restricted"


def test_unknown_locality_fails_safe():
    class _NoTruth:
        pass
    assert _locality_of(_NoTruth()) == "unknown"


def test_provider_registration_recorded():
    reg = build_capability_registry(manager=_FakeManager())
    names = {p.name for p in reg.providers()}
    assert "local-daemon" in names
    assert "v5.compute" in names
    assert "v5.intake" in names
    assert "knowledge.connectors" in names


def test_duplicate_spec_rejected():
    from rama_server.v5.capabilities import CapabilityRegistry, CapabilitySpec, \
        CapabilityStatus
    from rama_server.v5.contracts import DataClass
    reg = CapabilityRegistry()
    spec = CapabilitySpec(
        id="x.1", kind=CapabilityKind.CHAT, provider="p", version="1",
        inputs=(), outputs=(), locality="local",
        data_class_ceiling=DataClass.RESTRICTED, streaming=False,
        failure_modes=(), status=CapabilityStatus.AVAILABLE, source="t")
    reg.register_spec(spec)
    reg.register_spec(spec)  # identical → no-op
    with pytest.raises(ValueError):
        reg.register_spec(CapabilitySpec(
            id="x.1", kind=CapabilityKind.CHAT, provider="OTHER",
            version="1", inputs=(), outputs=(), locality="remote",
            data_class_ceiling=DataClass.INTERNAL, streaming=False,
            failure_modes=(), status=CapabilityStatus.AVAILABLE,
            source="t"))


def test_remote_spec_cannot_ceiling_restricted():
    from rama_server.v5.capabilities import CapabilitySpec, CapabilityStatus
    from rama_server.v5.contracts import DataClass
    with pytest.raises(ValueError):
        CapabilitySpec(
            id="bad.1", kind=CapabilityKind.FETCH, provider="p",
            version="1", inputs=(), outputs=(), locality="remote",
            data_class_ceiling=DataClass.RESTRICTED, streaming=False,
            failure_modes=(), status=CapabilityStatus.AVAILABLE, source="t")


# ------------------------------------------------------------------ HTTP

def test_flag_off_404(tmp_path):
    with _client(tmp_path, enabled=False) as c:
        u = register(c, "capoff")
        assert u.req("GET", "/api/v5/capabilities").status_code == 404


def test_unauthenticated_401(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        assert c.get("/api/v5/capabilities").status_code == 401


def test_endpoint_lists_capabilities(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        u = register(c, "caplist")
        r = u.req("GET", "/api/v5/capabilities")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["schema_version"] == "v5.capabilities/3"
        caps = {cap["id"]: cap for cap in body["capabilities"]}
        # echo backend is local + has embedder (embedding_model configured)
        chat = caps["model.local-daemon.chat"]
        assert chat["locality"] == "local"
        assert chat["data_class_ceiling"] == "restricted"
        assert chat["status"] == "available"
        assert chat["streaming"] is True
        assert "model.local-daemon.embed" in caps
        # compute ops present and flag-gated honestly
        desc = caps["compute.describe"]
        assert desc["status"] == "available"
        assert desc["locality"] == "local"
        assert desc["enabled"] is False  # v5.data_compute off in this config
        # declared-only entries are visible but honest
        assert caps["provider.rerank"]["status"] == "declared-only"
        assert caps["session.browser"]["status"] == "declared-only"
        assert caps["provider.transcribe"]["status"] in {
            "available", "unavailable"}
        assert body["counts"]["unavailable"] == sum(
            cap["status"] == "unavailable" for cap in body["capabilities"])
        assert body["counts"]["declared_only"] >= 3
        # providers section aggregates registrations
        pnames = {p["name"] for p in body["providers"]}
        assert "v5.compute" in pnames and "knowledge.connectors" in pnames
        assert {"local-tesseract", "local-whisper", "local-ffmpeg"} <= pnames
        model_provider = next(p for p in body["providers"]
                              if p["name"] == "local-daemon")
        assert model_provider["health"] == "ready"


def test_host_resource_snapshot_is_discovered_at_startup_and_authenticated(
        tmp_path, monkeypatch):
    from rama_server.v5 import host_resources

    snapshot = {
        "cpu": {"logical_count": 8, "available_count": 6},
        "memory": {"total_bytes": 16_000, "available_bytes": 8_000},
        "accelerators": [{"kind": "cpu", "available": True}],
    }
    monkeypatch.setattr(
        host_resources, "discover_host_resources", lambda: snapshot)
    with _client(tmp_path, enabled=True) as c:
        assert c.get("/api/v5/capabilities/host").status_code == 401
        user = register(c, "hostresource")
        response = user.req("GET", "/api/v5/capabilities/host")
        assert response.status_code == 200
        assert response.json() == {
            "schema_version": "v1.host-resources",
            "resources": snapshot,
        }


def test_host_resource_endpoint_respects_capability_flag(tmp_path):
    with _client(tmp_path, enabled=False) as c:
        user = register(c, "hostresourceoff")
        assert user.req(
            "GET", "/api/v5/capabilities/host").status_code == 404


def test_locality_follows_backend_swap_same_app(tmp_path):
    """MA #3 regression: the HTTP surface must not serve a stale cached
    registry. Swapping the active model backend local→remote→local on the
    SAME app instance must be reflected on the very next GET."""
    app = create_app(_settings(tmp_path, enabled=True),
                     frontend_dist=tmp_path / "nodist")
    manager = app.state.models
    with TestClient(app) as c:
        u = register(c, "capswap")

        def chat_cap():
            body = u.req("GET", "/api/v5/capabilities").json()
            return {cap["id"]: cap
                    for cap in body["capabilities"]}["model.local-daemon.chat"]

        # echo backend → local
        assert chat_cap()["locality"] == "local"
        assert chat_cap()["data_class_ceiling"] == "restricted"

        orig_backend, orig_embedder = manager.backend, manager.embedder
        try:
            # local → remote (ModelManager.activate-equivalent transport swap)
            manager.backend = _FakeBackend(is_local=False)
            manager.embedder = _FakeBackend(is_local=False)
            spec = chat_cap()
            assert spec["locality"] == "remote"
            assert spec["data_class_ceiling"] == "internal"
            # embed capability still present (embedder set) but remote
            body = u.req("GET", "/api/v5/capabilities").json()
            embed = {cap["id"]: cap for cap in body["capabilities"]}[
                "model.local-daemon.embed"]
            assert embed["locality"] == "remote"

            # remote → local
            manager.backend = orig_backend
            manager.embedder = orig_embedder
            spec = chat_cap()
            assert spec["locality"] == "local"
            assert spec["data_class_ceiling"] == "restricted"
        finally:
            manager.backend, manager.embedder = orig_backend, orig_embedder


# ---------------------------------------------------------------------------
# capability_engines layer — error taxonomy, prompt catalog, export formats,
# marker_kinds contract, AssetStore.recent owner filtering
# ---------------------------------------------------------------------------

from rama_server.v5 import capability_engines as ce  # noqa: E402
from rama_server.v5 import mm_orchestrate as mm  # noqa: E402


class _S:
    project_root = Path(tempfile.gettempdir())
    data_root = Path(tempfile.gettempdir())


_ECTX = {"settings": _S(), "user_id": "u1"}


def test_unknown_capability_code():
    r = ce.execute_capability("nope.missing", _ECTX, {})
    assert r["ok"] is False and r["code"] == "unknown"


def test_python_execution_uses_current_interpreter():
    result = ce.execute_capability(
        "compute.python", _ECTX, {"code": "print('Rama compute ready')"})
    assert result["ok"] is True, result
    assert result["stdout"].strip() == "Rama compute ready"


def test_unavailable_capability_code():
    listing = ce.capability_listing(_ECTX)
    unavail = [c for c in listing if not c["available"]]
    if not unavail:
        pytest.skip("all capabilities available in this env")
    r = ce.execute_capability(unavail[0]["id"], _ECTX, {})
    assert r["ok"] is False and r["code"] == "unavailable"


def test_audio_transcribe_executor_requires_configured_local_model(monkeypatch):
    import rama_server.v5.media as media
    monkeypatch.setattr(media, "_engine_status", lambda: {
        "stt": False, "stt_engine": True,
    })
    entry = next(cap for cap in ce.capability_listing(_ECTX)
                 if cap["id"] == "audio.transcribe")
    assert entry["available"] is False
    assert "whisper.cpp model" in entry["reason"]


def test_transcription_executor_enforces_media_upload_limit(monkeypatch):
    import rama_server.v5.media as media
    monkeypatch.setattr(media, "MAX_UPLOAD_BYTES", 2)
    result = ce._exec_transcribe(_ECTX, {"audio_b64": "AAAAAA=="})
    assert result["ok"] is False
    assert "25 MB" in result["error"]


def test_prompt_catalog_shape():
    cat = ce.prompt_catalog(_ECTX)
    assert cat, "prompt catalog empty"
    for entry in cat:
        assert {"id", "description", "modality", "params",
                "available"} <= set(entry)
        assert "meta" not in entry["id"]
        for p in entry["params"].values():
            assert {"type", "required"} <= set(p)


def test_export_format_parsing():
    assert mm._pick_format("export this as a csv report") == "csv"
    assert mm._pick_format("give me a pdf") == "pdf"
    assert mm._pick_format("download the xlsx") == "xlsx"
    assert mm._pick_format("download the docx") == "docx"


def test_orchestrate_marker_kinds_accepted():
    blocks = mm.orchestrate("hi", "hello", [], _ECTX,
                            marker_kinds={"image", "audio", "document"})
    assert isinstance(blocks, list)


def test_asset_store_recent(tmp_path):
    import uuid
    from rama_server.v5.assets import AssetStore, AssetRecord
    store = AssetStore(tmp_path)
    rec = AssetRecord(
        asset_id=uuid.uuid4().hex[:24],
        content_hash="h" + uuid.uuid4().hex[:8],
        media_type="image/png", byte_size=3, kind="file",
        filename="x.png", caption="cap",
        locator={"origin": "capability", "owner": "u1"})
    store.put(rec, b"png", document_key="doc-test")
    rows = store.recent(owner="u1")
    assert any(r["asset_id"] == rec.asset_id for r in rows)
    assert store.recent(owner="other") == []
