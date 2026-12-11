from __future__ import annotations

import json

from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings


def test_lifespan_starts_vision_manager_without_blocking_on_missing_assets(tmp_path, monkeypatch):
    config = {
        "paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "vision": {"enabled": True, "helper": {
            "url": "http://127.0.0.1:8080", "model_path": "missing.gguf",
            "projector_path": "missing.mmproj",
        }},
    }
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config))
    settings = load_settings(config_path, tmp_path)
    class OfflineVision:
        def __init__(self, *_args, **_kwargs):
            pass

        async def health(self):
            return {"ok": False, "error": "server unavailable"}

        async def close(self):
            return None

    monkeypatch.setattr("rama_server.llm.vision_manager.LocalVisionProvider", OfflineVision)
    app = create_app(settings, load_model=False, frontend_dist=tmp_path / "no-dist")
    with TestClient(app):
        assert app.state.vision_manager.snapshot()["state"] in {"starting", "degraded"}
