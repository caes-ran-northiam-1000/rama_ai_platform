from __future__ import annotations

import base64
import io

from PIL import Image
import pytest
from reportlab.pdfgen import canvas

from rama_server.v5.media import render_pdf_pages_for_vision


def test_pdf_pages_render_to_bounded_jpegs_for_vision(tmp_path):
    pytest.importorskip("pypdfium2")
    path = tmp_path / "chart.pdf"
    pdf = canvas.Canvas(str(path), pagesize=(500, 300))
    pdf.drawString(40, 250, "Quarterly revenue")
    pdf.line(40, 50, 450, 50)
    pdf.save()

    result = render_pdf_pages_for_vision(path.read_bytes(), "chart.pdf", 1)

    assert result["status"] == "ok", result
    assert result["location"] == "local"
    assert result["persisted"] is False
    assert len(result["frames"]) == 1
    frame = result["frames"][0]
    assert frame["name"] == "chart.pdf · page 1"
    assert frame["mime_type"] == "image/jpeg"
    image = base64.b64decode(frame["data"], validate=True)
    assert len(image) <= 4 * 1024 * 1024
    with Image.open(io.BytesIO(image)) as rendered:
        assert rendered.format == "JPEG"
        assert rendered.width <= 1600
