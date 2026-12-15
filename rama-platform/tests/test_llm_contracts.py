from __future__ import annotations

import asyncio
import pytest

from rama_server.llm.base import (AudioPart, BackendError, ChatMessage, ImagePart, VideoPart,
                                  gemini_content, openai_content)
from rama_server.llm.contracts import (
    AdapterCapabilities, Completed, ProviderError, StructuredOutputSpec,
    TextDelta, ToolCall, ToolDefinition, normalize_routing_policy,
    parse_structured_output, validate_event_sequence, validate_tool_call,
)
from rama_server.llm.orchestration import ModelRouteRequest
from rama_server.llm.backends import OpenAICompatBackend


def test_adapter_capabilities_require_real_implementation():
    declared = AdapterCapabilities(modalities_in=frozenset({"text", "image"}),
                                   tool_calling=True)
    required = AdapterCapabilities(modalities_in=frozenset({"image"}),
                                   tool_calling=True)
    assert declared.supports(required)
    assert not AdapterCapabilities().supports(required)


def test_structured_output_parses_and_validates_nested_schema():
    spec = StructuredOutputSpec(schema={
        "type": "object", "required": ["answer"],
        "additionalProperties": False,
        "properties": {"answer": {"type": "string", "minLength": 1}},
    })
    assert parse_structured_output('{"answer":"42"}', spec).value == {"answer": "42"}
    with pytest.raises(BackendError, match="Missing required"):
        parse_structured_output("{}", spec)


def test_structured_output_rejects_invalid_json_and_unknown_schema_keywords():
    with pytest.raises(BackendError, match="invalid JSON"):
        parse_structured_output("{", StructuredOutputSpec(schema={"type": "object"}))
    with pytest.raises(BackendError, match="Unsupported JSON Schema"):
        parse_structured_output('{"x":1}', StructuredOutputSpec(
            schema={"type": "object", "oneOf": []}))


def test_tool_call_must_be_declared_and_arguments_must_match_schema():
    tool = ToolDefinition("lookup", "Look up a record", {
        "type": "object", "required": ["id"],
        "properties": {"id": {"type": "string"}},
        "additionalProperties": False,
    })
    assert validate_tool_call(ToolCall("call-1", "lookup", {"id": "A1"}), [tool]) is tool
    with pytest.raises(BackendError, match="undeclared"):
        validate_tool_call(ToolCall("call-2", "delete", {}), [tool])
    with pytest.raises(BackendError, match="Missing required"):
        validate_tool_call(ToolCall("call-3", "lookup", {}), [tool])


def test_routing_policy_aliases_are_normalized_and_used_by_router():
    assert normalize_routing_policy("cheapest") == "cost"
    assert normalize_routing_policy("fastest") == "latency"
    assert normalize_routing_policy("privacy-first") == "locality"
    assert ModelRouteRequest(strategy="quality-first").strategy == "quality"
    assert ModelRouteRequest(strategy="local-first").strategy == "locality"
    with pytest.raises(ValueError):
        normalize_routing_policy("random")


def test_provider_event_protocol_rejects_events_after_terminal():
    validate_event_sequence([TextDelta("hi"), Completed()])
    validate_event_sequence([ProviderError("unavailable", "offline", retryable=True)])
    with pytest.raises(BackendError, match="after terminal"):
        validate_event_sequence([Completed(), TextDelta("late")])


def test_openai_compatible_native_tool_and_structured_output_events():
    class Response:
        status_code = 200
        text = ""
        def json(self):
            return {
                "choices": [{
                    "message": {
                        "content": None,
                        "tool_calls": [{
                            "id": "call-9",
                            "function": {"name": "lookup", "arguments": '{"id":"A9"}'},
                        }],
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
            }

    class Client:
        def __init__(self):
            self.payload = None
        async def post(self, path, json):
            self.payload = json
            return Response()

    backend = OpenAICompatBackend.__new__(OpenAICompatBackend)
    backend.model = "test-model"
    backend.base_url = "https://example.invalid/v1"
    backend.client = Client()
    tool = ToolDefinition("lookup", "Look up a record", {
        "type": "object", "required": ["id"],
        "properties": {"id": {"type": "string"}},
    })
    from rama_server.llm.contracts import AdapterRequest, GenParams, ToolCall, Usage
    request = AdapterRequest(messages=[], params=GenParams(), tools=[tool])
    async def collect():
        return [event async for event in backend.stream_events(request)]
    events = asyncio.run(collect())
    assert any(isinstance(event, ToolCall) and event.call_id == "call-9" for event in events)
    assert any(isinstance(event, Usage) and event.total_tokens == 16 for event in events)
    assert backend.client.payload["tools"][0]["function"]["name"] == "lookup"
    assert backend.client.payload["tool_choice"] == "auto"


def test_model_manager_routes_native_tool_calls_end_to_end():
    from rama_server.llm.manager import ModelManager
    from rama_server.llm.orchestration import ModelRouteRequest
    from rama_server.llm.contracts import Completed, ToolCall
    from pathlib import Path
    import threading

    class NativeBackend:
        name = "openai"
        supports_embeddings = False
        is_local = False
        def info(self):
            return {"backend": self.name, "model": "native-test", "loaded": True}
        async def health(self):
            return {"ok": True}
        async def stream(self, messages, params, cancel):
            if False:
                yield ""
        async def stream_events(self, request):
            self.last_params = request.params
            yield ToolCall("call-native", "lookup", {"id": "N1"})
            yield Completed(finish_reason="tool_calls")
        async def close(self):
            return None

    manager = ModelManager(Path.cwd(), [])
    backend = NativeBackend()
    manager._register_provider("native", backend, "openai", {
        "capabilities": ["tool-use", "structured-output"],
        "context_window": 100, "max_output_tokens": 10,
    })
    tool = ToolDefinition("lookup", "Look up a record", {
        "type": "object", "required": ["id"],
        "properties": {"id": {"type": "string"}},
    })
    async def collect():
        try:
            events = [event async for event in manager.stream_events(
                [], __import__("rama_server.llm.base", fromlist=["GenParams"]).GenParams(),
                threading.Event(), tools=[tool],
                route_request=ModelRouteRequest(output_tokens=10),
            )]
            assert backend.last_params.max_new_tokens == 10
            return events
        finally:
            await manager.close()
    events = asyncio.run(collect())
    assert any(isinstance(event, ToolCall) and event.call_id == "call-native" for event in events)
    assert isinstance(events[-1], Completed)


def test_openai_audio_conversion_is_limited_to_supported_input_formats():
    audio = AudioPart("audio", "audio/wav", "YmFzZTY0")
    encoded = openai_content(ChatMessage("user", [audio]))
    assert encoded[0]["type"] == "input_audio"
    assert encoded[0]["input_audio"]["format"] == "wav"
    with pytest.raises(BackendError, match="use WAV or MP3"):
        openai_content(ChatMessage("user", [
            AudioPart("audio", "audio/ogg", "YmFzZTY0")]))


def test_gemini_audio_and_video_parts_convert_to_inline_data():
    audio = AudioPart("audio", "audio/mpeg", "YXVkaW8=")
    video = VideoPart("video", "video/mp4", data="dmlkZW8=")
    encoded = gemini_content(ChatMessage("user", [audio, video]))
    assert encoded == [
        {"inline_data": {"mime_type": "audio/mpeg", "data": "YXVkaW8="}},
        {"inline_data": {"mime_type": "video/mp4", "data": "dmlkZW8="}},
    ]


def test_gemini_video_frame_fallback_requires_explicit_frames():
    frame = ImagePart("image", "image/jpeg", "ZnJhbWU=")
    encoded = gemini_content(ChatMessage("user", [
        VideoPart("video", "video/mp4", frames=[frame])]))
    assert encoded == [{"inline_data": {"mime_type": "image/jpeg", "data": "ZnJhbWU="}}]
    with pytest.raises(BackendError, match="requires video data"):
        gemini_content(ChatMessage("user", [VideoPart("video", "video/mp4")]))

def test_schema_definition_is_validated_even_for_absent_optional_properties():
    spec = StructuredOutputSpec(schema={
        "type": "object",
        "properties": {"optional": {"type": "string", "format": "date"}},
    })
    with pytest.raises(BackendError, match="Unsupported JSON Schema"):
        parse_structured_output("{}", spec)


def test_schema_definition_rejects_malformed_constraints_and_required_fields():
    with pytest.raises(BackendError, match="minLength"):
        parse_structured_output('{"value":"ok"}', StructuredOutputSpec(schema={
            "type": "object", "properties": {
                "value": {"type": "string", "minLength": -1},
            },
        }))
    with pytest.raises(BackendError, match="lack property schemas"):
        parse_structured_output("{}", StructuredOutputSpec(schema={
            "type": "object", "required": ["missing"], "properties": {},
        }))
    with pytest.raises(BackendError, match="additionalProperties"):
        parse_structured_output("{}", StructuredOutputSpec(schema={
            "type": "object", "additionalProperties": "yes",
        }))


def test_tool_schema_rejects_unsupported_optional_nested_constraint():
    tool = ToolDefinition("lookup", "Look up a record", {
        "type": "object", "properties": {
            "optional": {"type": "array", "items": {
                "type": "string", "pattern": "^[a-z]+$",
            }},
        },
    })
    with pytest.raises(BackendError, match="Unsupported JSON Schema"):
        validate_tool_call(ToolCall("call-schema", "lookup", {}), [tool])



def test_usage_normalizes_total_and_tracks_cache_and_reasoning_tokens():
    from rama_server.llm.contracts import Usage

    usage = Usage(input_tokens=120, output_tokens=30,
                  cache_read_tokens=80, cache_write_tokens=10,
                  reasoning_tokens=12)
    assert usage.total_tokens == 150
    assert usage.cache_read_tokens == 80
    assert usage.cache_write_tokens == 10
    assert usage.reasoning_tokens == 12


@pytest.mark.parametrize("kwargs", [
    {"input_tokens": True},
    {"cache_read_tokens": -1},
    {"reasoning_tokens": 1.5},
    {"estimated_cost": float("nan")},
])
def test_usage_rejects_invalid_accounting_values(kwargs):
    from rama_server.llm.contracts import Usage

    with pytest.raises(ValueError):
        Usage(**kwargs)


def test_schema_rejects_unhashable_type_and_inapplicable_constraints():
    from rama_server.llm.contracts import StructuredOutputSpec, parse_structured_output

    with pytest.raises(BackendError, match="Unsupported or missing"):
        parse_structured_output("{}", StructuredOutputSpec(schema={"type": ["object"]}))
    with pytest.raises(BackendError, match="String-only"):
        parse_structured_output("{}", StructuredOutputSpec(schema={"type": "object", "minLength": 1}))
