import pytest

from rama_server.llm.base import (
    BackendError, ChatMessage, DocumentPart, TextPart, anthropic_content,
    gemini_content, openai_content,
)
from rama_server.llm.capabilities import (
    adapter_supports, model_adapter_supports, model_supports,
)
from rama_server.rag.pipeline import AnswerRequest, build_messages
from rama_server.llm.vision_routing import select_image_path


def _pdf_message():
    return ChatMessage("user", [
        TextPart("text", "Summarize this document."),
        DocumentPart(
            "document", "application/pdf", "report.pdf", "",
            "att_" + "a" * 32, data="JVBERi0xLjQ="),
    ])


def test_anthropic_and_gemini_encode_pdf_bytes_natively():
    message = _pdf_message()

    anthropic = anthropic_content(message)
    assert anthropic[1] == {
        "type": "document",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": "JVBERi0xLjQ=",
        },
    }
    assert gemini_content(message)[1] == {
        "inline_data": {
            "mime_type": "application/pdf",
            "data": "JVBERi0xLjQ=",
        },
    }


def test_openai_compatible_adapter_does_not_claim_native_pdf_support():
    with pytest.raises(BackendError, match="cannot encode document"):
        openai_content(_pdf_message())


def test_native_document_adapters_reject_missing_or_unsupported_data():
    message = ChatMessage("user", [DocumentPart(
        "document", "application/msword", "report.doc", "",
        data="YWJj")])

    with pytest.raises(BackendError, match="PDF attachments only"):
        anthropic_content(message)
    with pytest.raises(BackendError, match="PDF attachments only"):
        gemini_content(message)


def test_document_input_is_a_declared_model_capability():
    assert model_supports(
        {"capabilities": ["document-in"]}, "document")
    assert model_supports({"supports_documents": True}, "document-in")
    assert not model_supports({"capabilities": ["text"]}, "document-in")


def test_adapter_capabilities_gate_native_modality_routing():
    assert adapter_supports({"backend": "anthropic"}, "document-in")
    assert not adapter_supports({"backend": "openai"}, "document-in")
    assert not model_adapter_supports(
        {"backend": "openai", "supports_documents": True}, "document-in")

    route = select_image_path(
        {"backend": "openai", "supports_images": True},
        [{"mime_type": "image/png"}],
        {"vision": {"native_enabled": True}},
        helper_healthy=False,
    )
    assert route.path == "native"

    route = select_image_path(
        {"backend": "transformers", "supports_images": True},
        [{"mime_type": "image/png"}],
        {"vision": {"native_enabled": True}},
        helper_healthy=False,
    )
    assert route.path == "preview"


def test_pipeline_keeps_native_document_part_on_the_user_turn():
    messages = build_messages(
        "system", "", [], AnswerRequest(
            question="Summarize this.",
            native_document_attachments=[{
                "attachment_id": "att_" + "a" * 32,
                "name": "report.pdf",
                "mime_type": "application/pdf",
                "data": "JVBERi0xLjQ=",
            }],
        ))

    content = messages[-1].content
    assert isinstance(content, list)
    assert any(
        isinstance(part, DocumentPart)
        and part.filename == "report.pdf"
        and part.data == "JVBERi0xLjQ="
        for part in content)
