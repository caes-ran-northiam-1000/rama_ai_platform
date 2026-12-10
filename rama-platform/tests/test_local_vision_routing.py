from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from conftest import register


def test_chat_routes_image_attachment_to_vision_provider(client: TestClient, monkeypatch):
    user = register(client, "visionuser")
    client.app.state.settings.vision_helper_model_id = "smol-local-helper"
    class Vision:
        called = False
        async def health(self):
            return {"ok": True}
        async def analyze(self, image, mime_type, question):
            self.called = True
            assert image == b"image-data"
            assert mime_type == "image/png"
            assert question == "What is in the picture?"
            return "A red square."
    vision = Vision()
    client.app.state.vision = vision
    captured = {}
    original = client.app.state.pipeline.run
    async def run(request, cancel):
        captured["attachments"] = request.attachments_text
        async for event in original(request, cancel):
            yield event
    monkeypatch.setattr(client.app.state.pipeline, "run", run)
    response = user.req("POST", "/api/chat/stream", json={
        "question": "What is in the picture?", "save": False,
        "image_attachments": [{"name": "square.png", "mime_type": "image/png",
                               "data": base64.b64encode(b"image-data").decode()}],
    })
    assert response.status_code == 200
    assert vision.called
    assert "A red square." in captured["attachments"]


def test_chat_keeps_unavailable_vision_on_preview_path(client: TestClient):
    user = register(client, "visiondown")
    client.app.state.vision = None
    response = user.req("POST", "/api/chat/stream", json={
        "question": "Describe this", "save": False,
        "image_attachments": [{"name": "a.png", "mime_type": "image/png",
                               "data": base64.b64encode(b"x").decode()}],
    })
    assert response.status_code == 200


def test_native_route_passes_image_parts_into_chat_pipeline(client: TestClient, monkeypatch):
    user = register(client, "nativeroute")
    client.app.state.settings.raw.setdefault("model", {})["supports_images"] = True
    client.app.state.vision = None
    captured = {}
    original = client.app.state.pipeline.run
    async def run(request, cancel):
        captured["images"] = request.image_attachments
        async for event in original(request, cancel):
            yield event
    monkeypatch.setattr(client.app.state.pipeline, "run", run)
    response = user.req("POST", "/api/chat/stream", json={
        "question": "What is in the picture?", "save": False,
        "image_attachments": [{"attachment_id": "fixture-1", "name": "square.png",
                               "mime_type": "image/png",
                               "data": base64.b64encode(b"image-data").decode()}],
    })
    assert response.status_code == 200
    assert captured["images"][0]["attachment_id"] == "fixture-1"
    assert captured["images"][0]["data"] == base64.b64encode(b"image-data").decode()
