from __future__ import annotations

import sys
import types

import pytest

from rama_server.llm.base import (
    AudioPart,
    BackendError,
    ChartPart,
    ChatMessage,
    DocumentPart,
    ImagePart,
    TextPart,
    VideoPart,
    anthropic_content,
    gemini_content,
    message_images,
    message_text,
    openai_content,
    render_chat_template,
    serialize_message,
)
from rama_server.llm.capabilities import (
    declared_model_capabilities,
    model_context_length,
    model_supports,
)


def test_model_capabilities_are_config_declared_and_legacy_compatible():
    profile = {"config": {
        "capabilities": ["vision", "audio-in", "video", "image-gen", "tool-use"],
        "context_length": 32768,
        "embedding_model": "local-embed",
    }}
    assert declared_model_capabilities(profile) == {
        "text", "vision", "audio-in", "video", "image-gen", "tool-use", "embeddings",
    }
    assert model_supports(profile, "image")
    assert model_supports(profile, "audio_in")
    assert model_supports(profile, "embed")
    assert not model_supports(profile, "audio-out")
    assert model_context_length(profile) == 32768
    assert model_context_length({"context_length": "invalid"}) is None


def test_model_capabilities_do_not_infer_optional_modalities():
    assert declared_model_capabilities({"backend": "arbitrary"}) == {"text"}
    assert not model_supports({}, "vision")
    assert not model_supports({}, "video")


def test_unified_message_parts_preserve_textual_sidecar_content():
    image = ImagePart("image", "image/png", "aW1hZ2U=")
    message = ChatMessage("user", [
        TextPart("text", "Read these files: "),
        DocumentPart("document", "application/pdf", "brief.pdf", "Project deadline: Friday."),
        AudioPart("audio", "audio/wav", "YXVkaW8=", transcript="Call me at noon."),
        VideoPart("video", "video/mp4", transcript="Scene: a red car turns left."),
        ChartPart("chart", {"values": [{"x": "A", "y": 2}]}, alt_text="A has value 2."),
        image,
    ])
    assert message_text(message) == (
        "Read these files: Project deadline: Friday.Call me at noon."
        "Scene: a red car turns left.A has value 2."
    )
    assert message_images(message) == [image]
    serialized = serialize_message(message)
    assert [part["type"] for part in serialized["content"]] == [
        "text", "document", "audio", "video", "chart", "image",
    ]


@pytest.mark.parametrize(("encode", "message"), [
    (openai_content, "cannot encode document"),
    (anthropic_content, "accepts native PDF attachments only"),
    (gemini_content, "accepts native PDF attachments only"),
])
def test_provider_adapters_reject_unrouted_modalities(encode, message):
    with pytest.raises(BackendError, match=message):
        encode(ChatMessage("user", [
            TextPart("text", "Question"),
            DocumentPart(
                "document",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "x.docx",
                "contents",
            ),
        ]))


def test_provider_adapters_keep_existing_text_and_image_support():
    image = ImagePart("image", "image/png", "aW1hZ2U=")
    message = ChatMessage("user", [TextPart("text", "What is shown?"), image])
    assert openai_content(message)[0] == {
        "type": "text", "text": "What is shown?",
    }
    assert anthropic_content(message)[1]["type"] == "image"
    assert gemini_content(message)[1]["inline_data"]["mime_type"] == "image/png"


def test_text_only_prompt_adapter_does_not_silently_discard_media():
    with pytest.raises(BackendError, match="text-only prompt adapter cannot encode image"):
        render_chat_template([
            ChatMessage("user", [TextPart("text", "Describe"), ImagePart("image", "image/png", "eA==")])
        ])


def test_scanned_pdf_ocr_requires_optional_renderer_and_tesseract(monkeypatch, tmp_path):
    import rama_server.rag.parsers as parsers

    monkeypatch.setitem(sys.modules, "pypdfium2", None)
    output, notice = parsers._ocr_scanned_pdf(str(tmp_path / "scan.pdf"), [1])
    assert output == {}
    assert "pdf-ocr" in notice and "Tesseract" in notice


def test_scanned_pdf_ocr_uses_bounded_page_render_and_tesseract(monkeypatch, tmp_path):
    import rama_server.rag.parsers as parsers

    class Image:
        def save(self, target, format):
            assert format == "PNG"
            target.write(b"png bytes")

    class Rendered:
        def to_pil(self):
            return Image()

    class Page:
        def __init__(self):
            self.closed = False

        def get_size(self):
            return 5000, 4000

        def render(self, scale):
            assert scale == pytest.approx(0.48)
            return Rendered()

        def close(self):
            self.closed = True

    pages = [Page() for _ in range(parsers.MAX_PDF_OCR_PAGES)]

    class Pdf:
        def __init__(self, _path):
            self.closed = False

        def __getitem__(self, index):
            return pages[index]

        def close(self):
            self.closed = True

    monkeypatch.setitem(sys.modules, "pypdfium2", types.SimpleNamespace(PdfDocument=Pdf))
    monkeypatch.setattr(parsers.shutil, "which", lambda binary: "/tools/tesseract")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return types.SimpleNamespace(returncode=0, stdout=b"Scanned page text.")

    monkeypatch.setattr(parsers.subprocess, "run", run)
    result, notice = parsers._ocr_scanned_pdf(
        str(tmp_path / "scan.pdf"),
        list(range(1, parsers.MAX_PDF_OCR_PAGES + 3)))
    assert len(result) == parsers.MAX_PDF_OCR_PAGES
    assert result[1] == "Scanned page text."
    assert len(calls) == parsers.MAX_PDF_OCR_PAGES
    assert calls[0][0] == ["/tools/tesseract", "stdin", "stdout", "--psm", "6"]
    assert calls[0][1]["input"] == b"png bytes"
    assert calls[0][1]["timeout"] == parsers.PDF_OCR_TIMEOUT
    assert "limited to" in notice
    assert all(page.closed for page in pages)


def test_pdf_parser_adds_ocr_text_for_pages_without_extractable_text(
        monkeypatch, tmp_path):
    from pypdf import PdfWriter
    import rama_server.rag.parsers as parsers

    pdf_path = tmp_path / "scan.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with pdf_path.open("wb") as stream:
        writer.write(stream)

    monkeypatch.setattr(
        parsers, "_ocr_scanned_pdf",
        lambda _path, pages: ({1: "OCR extracted text."}, None))
    sections = parsers._pdf(str(pdf_path))
    assert sections[0]["text"] == "OCR extracted text."
    assert sections[0]["page"] == 1
    assert sections[0]["document_meta"]["ocr_engine"] == "tesseract+pypdfium2"
