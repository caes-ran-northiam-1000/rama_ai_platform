from __future__ import annotations

import base64
import io

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from reportlab.pdfgen import canvas

from conftest import register


def _png_image() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (220, 40, 40)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_chat_routes_image_attachment_to_vision_provider(client: TestClient, monkeypatch):
    user = register(client, "visionuser")
    client.app.state.settings.vision_helper_model_id = "smol-local-helper"
    image = _png_image()

    class Vision:
        called = False
        async def analyze(self, image, mime_type, question):
            self.called = True
            assert image == _png_image()
            assert mime_type == "image/png"
            assert question == "What is in the picture?"
            return "A red square."

    vision = Vision()
    manager = client.app.state.vision_manager
    monkeypatch.setattr(manager, "snapshot", lambda: {"state": "ready"})
    monkeypatch.setattr(manager, "run", vision.analyze)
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
                               "data": base64.b64encode(image).decode()}],
    })
    assert response.status_code == 200
    assert vision.called
    assert "A red square." in captured["attachments"]


def test_chat_automatically_uses_local_ocr_when_vision_is_unavailable(
        client: TestClient, monkeypatch):
    user = register(client, "visiondown")
    monkeypatch.setattr(client.app.state.vision_manager, "snapshot",
                        lambda: {"state": "degraded"})
    from rama_server.v5 import media
    ocr_calls = []

    def ocr_image(data, filename):
        ocr_calls.append((data, filename))
        return {"status": "ok", "text": "Automatically detected label"}

    monkeypatch.setattr(media, "ocr_image", ocr_image)
    captured = {}
    original = client.app.state.pipeline.run

    async def run(request, cancel):
        captured["attachments"] = request.attachments_text
        async for event in original(request, cancel):
            yield event

    monkeypatch.setattr(client.app.state.pipeline, "run", run)
    response = user.req("POST", "/api/chat/stream", json={
        "question": "Describe this", "save": False,
        "image_attachments": [{"name": "a.png", "mime_type": "image/png",
                               "data": base64.b64encode(b"x").decode()}],
    })
    assert response.status_code == 200
    assert ocr_calls == [(b"x", "a.png")]
    assert "Vision analysis is unavailable" in captured["attachments"]
    assert "Automatically detected label" in captured["attachments"]
    assert "automatic local OCR fallback" in captured["attachments"]


def test_native_route_passes_image_parts_into_chat_pipeline(client: TestClient, monkeypatch):
    user = register(client, "nativeroute")
    model_config = client.app.state.settings.raw.setdefault("model", {})
    model_config["backend"] = "openai"
    model_config["supports_images"] = True
    image = _png_image()
    monkeypatch.setattr(client.app.state.vision_manager, "snapshot",
                        lambda: {"state": "degraded"})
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
                               "data": base64.b64encode(image).decode()}],
    })
    assert response.status_code == 200
    assert captured["images"][0]["attachment_id"] == "fixture-1"
    assert captured["images"][0]["data"] == base64.b64encode(image).decode()


def test_text_model_routes_rendered_pdf_pages_through_local_vision(
        client: TestClient, monkeypatch, tmp_path):
    pytest.importorskip("pypdfium2")
    user = register(client, "pdfvision")
    pdf_path = tmp_path / "chart.pdf"
    pdf = canvas.Canvas(str(pdf_path), pagesize=(500, 300))
    pdf.drawString(40, 250, "Quarterly revenue")
    pdf.save()
    uploaded = user.req(
        "POST", "/api/chat/attachments",
        files={"file": ("chart.pdf", pdf_path.read_bytes(), "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["attachment"]["id"]
    client.app.state.settings.raw.setdefault("vision", {})[
        "helper_model_id"] = "smol-local-helper"
    vision_calls = []

    class Vision:
        async def analyze(self, image, mime_type, question):
            vision_calls.append((image, mime_type, question))
            return "The chart title says Quarterly revenue."

    monkeypatch.setattr(client.app.state.vision_manager, "snapshot",
                        lambda: {"state": "ready"})
    monkeypatch.setattr(client.app.state.vision_manager, "run", Vision().analyze)
    captured = {}
    original = client.app.state.pipeline.run

    async def run(request, cancel):
        captured["attachments"] = request.attachments_text
        async for event in original(request, cancel):
            yield event

    monkeypatch.setattr(client.app.state.pipeline, "run", run)
    response = user.req("POST", "/api/chat/stream", json={
        "question": "What does this PDF show?", "save": False,
        "attachment_ids": [attachment_id],
    })

    assert response.status_code == 200, response.text
    assert len(vision_calls) == 1
    assert vision_calls[0][1] == "image/jpeg"
    assert "chart.pdf · page 1" in captured["attachments"]
    assert "Quarterly revenue" in captured["attachments"]
