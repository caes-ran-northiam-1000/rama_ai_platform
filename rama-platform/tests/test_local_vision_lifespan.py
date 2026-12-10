from __future__ import annotations

import json

from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings


def test_lifespan_skips_health_polling_when_local_model_assets_are_missing(tmp_path, monkeypatch):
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
    monkeypatch.setattr("rama_server.app.shutil.which", lambda _name: "/fake/llama-server")

    class OfflineVision:
        def __init__(self, *_args, **_kwargs):
            self.calls = 0

        async def health(self):
            self.calls += 1
            return {"ok": False, "error": "server unavailable"}

        async def close(self):
            return None

    monkeypatch.setattr("rama_server.llm.vision.LocalVisionProvider", OfflineVision)
    app = create_app(settings, load_model=False, frontend_dist=tmp_path / "no-dist")
    with TestClient(app):
        assert app.state.vision.calls == 1
        assert app.state.vision_server is None
