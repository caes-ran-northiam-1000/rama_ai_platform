from __future__ import annotations

import json

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from rama_server.app import create_app
from rama_server.settings import load_settings
from conftest import register


def _client(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "paths": {"users_store": "users", "data_root": "data"},
        "model": {"backend": "echo"},
        "vision": {"enabled": False},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
    }))
    settings = load_settings(config, tmp_path)
    app = create_app(settings, load_model=False, frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def test_chat_document_extraction_is_authenticated_local_and_ephemeral(tmp_path):
    pdf_path = tmp_path / "brief.pdf"
    pdf = canvas.Canvas(str(pdf_path))
    pdf.drawString(72, 720, "Rama document context acceptance marker 9382")
    pdf.save()

    with _client(tmp_path) as client:
        user = register(client, "docchat")
        response = user.req(
            "POST", "/api/media/document-text",
            files={"file": ("brief.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "ok"
        assert "acceptance marker 9382" in body["text"]
        assert body["filename"] == "brief.pdf"
        assert body["kind"] == "pdf"
        assert body["persisted"] is False


def test_chat_document_extraction_rejects_mismatched_format(tmp_path):
    with _client(tmp_path) as client:
        user = register(client, "docinvalid")
        response = user.req(
            "POST", "/api/media/document-text",
            files={"file": ("spoof.pdf", b"not a PDF", "application/pdf")},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "error"
        assert "does not match" in response.json()["error"]
