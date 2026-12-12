from __future__ import annotations

from io import BytesIO

import pytest

from rama_server.v5 import capability_engines


def test_pptx_engine_creates_one_slide_per_markdown_heading(monkeypatch):
    pptx = pytest.importorskip("pptx")
    captured = {}

    def store(_ctx, data, fmt, filename, caption=""):
        captured.update(data=data, fmt=fmt, filename=filename, caption=caption)
        return {"asset_id": "asset-123", "byte_size": len(data)}

    monkeypatch.setattr(capability_engines, "_store_artifact", store)
    result = capability_engines._exec_pptx({}, {
        "content": (
            "# Research brief\n\n"
            "## Overview\nThe first finding.\n\n"
            "## Evidence\nThe second finding."
        ),
        "filename": "brief",
        "caption": "Generated locally",
    })

    assert result["ok"] is True
    assert result["format"] == "pptx"
    assert captured["filename"] == "brief.pptx"
    assert captured["caption"] == "Generated locally"
    presentation = pptx.Presentation(BytesIO(captured["data"]))
    assert presentation.core_properties.title == "Research brief"
    assert [slide.shapes.title.text for slide in presentation.slides] == [
        "Overview", "Evidence",
    ]
    assert "The first finding." in presentation.slides[0].placeholders[1].text
