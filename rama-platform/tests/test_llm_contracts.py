from __future__ import annotations

import asyncio
import threading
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
        def __init__(self, *_args, **_kwargs):
            pass
        status_code = 200
        is_error = False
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
                "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16,
                          "prompt_tokens_details": {"cached_tokens": 2},
                          "completion_tokens_details": {"reasoning_tokens": 1}},
            }

    class Client:
        def __init__(self):
            self.payload = None
        async def post(self, path, json):
            self.payload = json
            return Response(path)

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
    assert any(isinstance(event, Usage) and event.total_tokens == 16
               and event.input_tokens == 10 and event.cached_input_tokens == 2
               and event.output_tokens == 3 and event.reasoning_tokens == 1
               for event in events)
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


def test_anthropic_native_tool_call_events_and_payload_mapping():
    from rama_server.llm.backends import NativeProviderBackend
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest, Usage

    class Response:
        is_error = False
        status_code = 200
        text = ""
        def json(self):
            return {
                "content": [{"type": "tool_use", "id": "toolu_1",
                             "name": "lookup", "input": {"id": "A1"}}],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 9, "output_tokens": 3,
                          "cache_read_input_tokens": 5,
                          "cache_creation_input_tokens": 2},
            }

    class Client:
        async def post(self, path, json, headers):
            self.path, self.payload, self.headers = path, json, headers
            return Response()

    backend = NativeProviderBackend.__new__(NativeProviderBackend)
    backend.name, backend.model = "anthropic", "claude-test"
    backend.base_url, backend.api_key = "https://api.anthropic.com", "test-key"
    backend.client = Client()
    tool = ToolDefinition("lookup", "Find a record", {
        "type": "object", "required": ["id"],
        "properties": {"id": {"type": "string"}},
    })
    request = AdapterRequest(
        messages=[ChatMessage("user", "find A1")], params=GenParams(),
        tools=[tool], tool_choice="required")
    async def collect():
        return [event async for event in backend.stream_events(request)]
    events = asyncio.run(collect())
    assert any(isinstance(event, ToolCall) and event.call_id == "toolu_1"
               and event.arguments == {"id": "A1"} for event in events)
    assert any(isinstance(event, Usage) and event.total_tokens == 19
               and event.input_tokens == 9 and event.cached_input_tokens == 5
               and event.cache_write_tokens == 2
               for event in events)
    assert backend.client.payload["tools"][0]["input_schema"]["type"] == "object"
    assert backend.client.payload["tool_choice"] == {"type": "any"}


def test_gemini_native_structured_output_and_usage_events():
    from rama_server.llm.backends import NativeProviderBackend
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest, StructuredOutput, Usage

    class Response:
        is_error = False
        status_code = 200
        text = ""
        def json(self):
            return {
                "candidates": [{
                    "content": {"parts": [{"text": '{"answer":"42"}'}]},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {
                    "promptTokenCount": 7, "candidatesTokenCount": 4,
                    "thoughtsTokenCount": 2, "totalTokenCount": 13,
                },
            }

    class Client:
        async def post(self, path, json, headers):
            self.path, self.payload, self.headers = path, json, headers
            return Response()

    backend = NativeProviderBackend.__new__(NativeProviderBackend)
    backend.name, backend.model = "gemini", "gemini-test"
    backend.base_url, backend.api_key = "https://generativelanguage.googleapis.com", "test-key"
    backend.client = Client()
    spec = StructuredOutputSpec(schema={
        "type": "object", "required": ["answer"],
        "properties": {"answer": {"type": "string"}},
        "additionalProperties": False,
    })
    request = AdapterRequest(
        messages=[ChatMessage("user", "answer")], params=GenParams(),
        response_format=spec)
    async def collect():
        return [event async for event in backend.stream_events(request)]
    events = asyncio.run(collect())
    assert any(isinstance(event, StructuredOutput)
               and event.value == {"answer": "42"} for event in events)
    assert any(isinstance(event, Usage)
               and event.input_tokens == 7
               and event.output_tokens == 4
               and event.reasoning_tokens == 2
               and event.total_tokens == 13
               and event.provider_metadata["thoughtsTokenCount"] == 2
               for event in events)
    assert backend.client.payload["generationConfig"]["responseMimeType"] == "application/json"
    assert backend.client.payload["generationConfig"]["responseSchema"]["type"] == "object"


def test_provider_registry_exposes_bounded_latency_percentiles_and_usage():
    from rama_server.llm.orchestration import ModelProviderRegistry
    registry = ModelProviderRegistry()
    registry.register(__import__(
        "rama_server.llm.orchestration", fromlist=["ModelProvider"]
    ).ModelProvider("metrics", OpenAICompatBackend.__new__(OpenAICompatBackend)))
    for latency in (10, 20, 30, 40, 50):
        registry.record_success("metrics", latency)
    registry.record_usage("metrics", 100, 25, 0.0042)
    health = registry.health("metrics")
    assert health["latency_p50_ms"] == 30
    assert health["latency_p95_ms"] == 50
    assert health["latency_sample_count"] == 5
    assert health["input_tokens"] == 100
    assert health["output_tokens"] == 25
    assert health["estimated_cost"] == 0.0042


def test_ollama_native_tool_call_events_and_usage():
    from rama_server.llm.backends import OllamaBackend
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest, Usage

    class Response:
        status_code = 200
        is_error = False
        text = ""
        def json(self):
            return {
                "message": {
                    "content": "",
                    "tool_calls": [{
                        "function": {
                            "name": "lookup",
                            "arguments": {"id": "A1"},
                        }
                    }],
                },
                "prompt_eval_count": 10,
                "eval_count": 4,
                "done_reason": "tool_calls",
            }

    class Client:
        async def post(self, path, json):
            self.path, self.payload = path, json
            return Response()

    backend = OllamaBackend.__new__(OllamaBackend)
    backend.model, backend.base_url = "qwen-test", "http://127.0.0.1:11434"
    backend.keep_alive, backend.client = -1, Client()
    tool = ToolDefinition("lookup", "Find a record", {
        "type": "object", "required": ["id"],
        "properties": {"id": {"type": "string"}},
    })
    request = AdapterRequest(
        messages=[ChatMessage("user", "find A1")], params=GenParams(),
        tools=[tool], tool_choice="required")
    async def collect():
        return [event async for event in backend.stream_events(request)]
    events = asyncio.run(collect())
    assert any(isinstance(event, ToolCall)
               and event.name == "lookup"
               and event.arguments == {"id": "A1"} for event in events)
    assert any(isinstance(event, Usage) and event.total_tokens == 14
               for event in events)
    assert backend.client.path == "/api/chat"
    assert backend.client.payload["stream"] is False
    assert backend.client.payload["tools"][0]["function"]["name"] == "lookup"


def test_ollama_native_structured_output_uses_json_schema():
    from rama_server.llm.backends import OllamaBackend
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest, StructuredOutput

    class Response:
        status_code = 200
        is_error = False
        text = ""
        def json(self):
            return {"message": {"content": '{"answer":"42"}'},
                    "prompt_eval_count": 5, "eval_count": 3,
                    "done_reason": "stop"}

    class Client:
        async def post(self, path, json):
            self.path, self.payload = path, json
            return Response()

    backend = OllamaBackend.__new__(OllamaBackend)
    backend.model, backend.base_url = "qwen-test", "http://127.0.0.1:11434"
    backend.keep_alive, backend.client = -1, Client()
    spec = StructuredOutputSpec(schema={
        "type": "object", "required": ["answer"],
        "properties": {"answer": {"type": "string"}},
        "additionalProperties": False,
    })
    request = AdapterRequest(
        messages=[ChatMessage("user", "answer")], params=GenParams(),
        response_format=spec)
    async def collect():
        return [event async for event in backend.stream_events(request)]
    events = asyncio.run(collect())
    assert any(isinstance(event, StructuredOutput)
               and event.value == {"answer": "42"} for event in events)
    assert backend.client.payload["format"]["type"] == "object"


def test_native_provider_request_is_cancelled_in_flight():
    from rama_server.llm.backends import _post_with_cancellation

    class Client:
        cancelled = False

        async def post(self, *_args, **_kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True

    async def scenario():
        client = Client()
        cancellation = threading.Event()
        request = asyncio.create_task(_post_with_cancellation(
            client, "https://provider.invalid", cancellation=cancellation))
        await asyncio.sleep(0.01)
        cancellation.set()
        result = await asyncio.wait_for(request, timeout=0.5)
        assert result is None
        assert client.cancelled

    asyncio.run(scenario())


def test_cancellation_aware_stream_reader_interrupts_pending_read():
    from rama_server.llm.backends import _iter_lines_with_cancellation

    class PendingLines:
        cancelled = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True

    async def scenario():
        lines = PendingLines()
        cancellation = threading.Event()
        async def consume():
            return [line async for line in _iter_lines_with_cancellation(
                lines, cancellation)]
        reader = asyncio.create_task(consume())
        await asyncio.sleep(0.01)
        cancellation.set()
        result = await asyncio.wait_for(reader, timeout=0.5)
        assert result == []
        assert lines.cancelled

    asyncio.run(scenario())


@pytest.mark.parametrize("backend_name", ["ollama", "openai", "anthropic", "gemini"])
def test_text_event_requests_use_streaming_legacy_transport(backend_name):
    from rama_server.llm.backends import (
        NativeProviderBackend, OllamaBackend, OpenAICompatBackend,
    )
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest, Completed, TextDelta

    if backend_name == "ollama":
        backend = OllamaBackend.__new__(OllamaBackend)
    elif backend_name == "openai":
        backend = OpenAICompatBackend.__new__(OpenAICompatBackend)
    else:
        backend = NativeProviderBackend.__new__(NativeProviderBackend)
        backend.name = backend_name

    calls = []
    async def fake_stream(messages, params, cancel):
        calls.append((messages, params, cancel))
        yield "streamed"
    backend.stream = fake_stream
    cancellation = threading.Event()
    request = AdapterRequest(
        messages=[ChatMessage("user", "hello")], params=GenParams(),
        cancellation=cancellation)

    async def collect():
        return [event async for event in backend.stream_events(request)]

    events = asyncio.run(collect())
    assert calls and calls[0][0] == request.messages
    assert any(isinstance(event, TextDelta) and event.text == "streamed"
               for event in events)
    assert isinstance(events[-1], Completed)


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
def test_native_provider_stream_uses_provider_sse_transport(provider):
    from rama_server.llm.backends import NativeProviderBackend
    from rama_server.llm.base import GenParams

    class Response:
        status_code = 200

        async def aread(self):
            return b""

        async def aiter_lines(self):
            if provider == "anthropic":
                yield 'event: content_block_delta'
                yield 'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"hello"}}'
                yield 'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":" world"}}'
            else:
                yield 'data: {"candidates":[{"content":{"parts":[{"text":"hello"}]}}]}'
                yield 'data: {"candidates":[{"content":{"parts":[{"text":" world"}]}}]}'

    class StreamContext:
        async def __aenter__(self):
            return Response()

        async def __aexit__(self, *_args):
            return False

    class Client:
        def stream(self, method, url, headers, json):
            self.method, self.url, self.headers, self.payload = method, url, headers, json
            return StreamContext()

    backend = NativeProviderBackend.__new__(NativeProviderBackend)
    backend.name, backend.model = provider, "test-model"
    backend.base_url, backend.api_key = "https://provider.test", "secret"
    backend.client = Client()
    messages = [ChatMessage("system", "be helpful"),
                ChatMessage("user", "hello")]
    async def collect():
        return [chunk async for chunk in backend.stream(
            messages, GenParams(), threading.Event())]

    chunks = asyncio.run(collect())
    assert chunks == ["hello", " world"]
    assert backend.client.method == "POST"
    if provider == "anthropic":
        assert backend.client.url.endswith("/v1/messages")
        assert backend.client.payload["stream"] is True
        assert backend.client.payload["system"] == "be helpful"
    else:
        assert ":streamGenerateContent?alt=sse" in backend.client.url
        assert backend.client.payload["systemInstruction"]["parts"][0]["text"] == "be helpful"


def test_openai_compatible_media_operations_validate_and_normalize_responses():
    class Response:
        status_code = 200
        headers = {"content-type": "audio/mpeg"}
        content = b"mp3-data"
        text = ""

        def __init__(self, path):
            self.path = path

        def json(self):
            if self.path in {"/images/generations", "/images/edits"}:
                return {"data": [{"b64_json": "aGVsbG8=", "mime_type": "image/png"}]}
            return {"text": "recognized speech"}

    class Client:
        def __init__(self):
            self.calls = []

        async def post(self, path, **kwargs):
            self.calls.append((path, kwargs))
            return Response(path)

    backend = OpenAICompatBackend.__new__(OpenAICompatBackend)
    backend.client = Client()

    async def scenario():
        transcript = await backend.transcribe_audio(
            b"wav-data", filename="clip.wav", media_type="audio/wav",
            language="en")
        audio, media_type = await backend.synthesize_speech(
            "Hello Rama", voice="alloy", response_format="mp3")
        image = await backend.generate_image("A mountain landscape", n=2)
        edited = await backend.edit_image(
            "Make it sunset", b"png-data", filename="source.png")
        assert transcript["text"] == "recognized speech"
        assert audio == b"mp3-data" and media_type == "audio/mpeg"
        assert image["data"][0]["b64_json"] == "aGVsbG8="
        assert edited["data"][0]["mime_type"] == "image/png"
        assert backend.client.calls[0][0] == "/audio/transcriptions"
        assert backend.client.calls[0][1]["files"]["file"][0] == "clip.wav"
        assert backend.client.calls[1][0] == "/audio/speech"
        assert backend.client.calls[2][0] == "/images/generations"
        assert backend.client.calls[2][1]["json"]["n"] == 2
        assert backend.client.calls[3][0] == "/images/edits"
        assert backend.client.calls[3][1]["files"]["image"][0] == "source.png"

    asyncio.run(scenario())


def test_openai_compatible_media_operations_reject_invalid_inputs():
    backend = OpenAICompatBackend.__new__(OpenAICompatBackend)

    async def scenario():
        with pytest.raises(BackendError, match="non-empty file"):
            await backend.transcribe_audio(b"")
        with pytest.raises(BackendError, match="non-empty text"):
            await backend.synthesize_speech(" ")
        with pytest.raises(BackendError, match="between 1 and 4"):
            await backend.generate_image("a cat", n=5)
        with pytest.raises(BackendError, match="non-empty image"):
            await backend.edit_image("edit", b"")
        with pytest.raises(BackendError, match="supports PNG"):
            await backend.edit_image("edit", b"image", media_type="image/gif")

    asyncio.run(scenario())


def test_media_capabilities_are_limited_to_adapters_with_media_operations():
    from rama_server.llm.capabilities import adapter_supports

    openai = {"backend": "openai"}
    ollama = {"backend": "ollama"}
    assert adapter_supports(openai, "audio-in")
    assert adapter_supports(openai, "audio-out")
    assert adapter_supports(openai, "image-gen")
    assert not adapter_supports(ollama, "audio-out")
    assert not adapter_supports(ollama, "image-gen")


@pytest.mark.parametrize("backend_name", ["ollama", "openai"])
def test_native_tool_or_schema_http_requests_are_cancelled(backend_name):
    from rama_server.llm.backends import OllamaBackend, OpenAICompatBackend
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest, StructuredOutputSpec

    class Client:
        cancelled = False

        async def post(self, *_args, **_kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True

    backend = (OllamaBackend.__new__(OllamaBackend)
               if backend_name == "ollama"
               else OpenAICompatBackend.__new__(OpenAICompatBackend))
    backend.model = "test-model"
    backend.client = Client()
    if backend_name == "ollama":
        backend.base_url = "http://localhost:11434"
        backend.keep_alive = -1
    cancellation = threading.Event()
    request = AdapterRequest(
        messages=[ChatMessage("user", "return json")],
        params=GenParams(),
        response_format=StructuredOutputSpec(schema={
            "type": "object", "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
        }),
        cancellation=cancellation)

    async def scenario():
        async def collect():
            return [event async for event in backend.stream_events(request)]
        task = asyncio.create_task(collect())
        await asyncio.sleep(0.02)
        cancellation.set()
        result = await asyncio.wait_for(task, timeout=0.5)
        assert result == []
        assert backend.client.cancelled

    asyncio.run(scenario())


def test_gemini_native_media_operations_use_supported_audio_and_image_payloads():
    import base64
    import wave
    import io
    from rama_server.llm.backends import NativeProviderBackend
    from rama_server.llm.capabilities import adapter_supports

    pcm = b"\x00\x00" * 240
    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(pcm)
    wav_bytes = wav_buffer.getvalue()

    class Response:
        status_code = 200
        text = ""
        def __init__(self, payload=None, headers=None):
            self.payload = payload or {}
            self.headers = headers or {}
        def json(self):
            return self.payload

    class Client:
        def __init__(self):
            self.calls = []
            self.deleted = []
        async def post(self, path, headers, json=None, content=None):
            self.calls.append((path, headers, json, content))
            if path.endswith("/upload/v1beta/files"):
                return Response(headers={"x-goog-upload-url": "https://generativelanguage.googleapis.com/upload/session"})
            if path == "https://generativelanguage.googleapis.com/upload/session":
                return Response({"file": {
                    "uri": "https://generativelanguage.googleapis.com/files/audio-1",
                    "name": "files/audio-1",
                }})
            if len([call for call in self.calls if call[2] is not None]) == 2:
                return Response({"output_text": "hello from audio",
                                 "usage": {"input_tokens": 10}})
            if len([call for call in self.calls if call[2] is not None]) == 3:
                return Response({"output_audio": {
                    "data": base64.b64encode(wav_bytes).decode(),
                    "mime_type": "audio/wav",
                }})
            return Response({"output_image": {
                "data": base64.b64encode(b"png-data").decode(),
                "mime_type": "image/png",
            }})
        async def delete(self, path, headers):
            self.deleted.append((path, headers))
            return Response()

    backend = NativeProviderBackend.__new__(NativeProviderBackend)
    backend.name, backend.model = "gemini", "gemini-test"
    backend.base_url, backend.api_key = "https://generativelanguage.googleapis.com", "test-key"
    backend.client = Client()

    async def scenario():
        transcript = await backend.transcribe_audio(
            b"wav-data", filename="clip.wav", media_type="audio/wav",
            language="en")
        audio, audio_type = await backend.synthesize_speech(
            "Hello Rama", voice="alloy", response_format="auto")
        image = await backend.generate_image("A mountain landscape", n=1)
        assert transcript["text"] == "hello from audio"
        assert audio_type == "audio/wav"
        with wave.open(io.BytesIO(audio), "rb") as wav:
            assert wav.getframerate() == 24000
            assert wav.getnchannels() == 1
            assert wav.readframes(240) == pcm
        assert image["data"][0]["mime_type"] == "image/png"
        assert base64.b64decode(image["data"][0]["b64_json"]) == b"png-data"
        calls = backend.client.calls
        assert calls[0][0].endswith("/upload/v1beta/files")
        assert calls[0][1]["X-Goog-Upload-Protocol"] == "resumable"
        assert calls[1][0] == "https://generativelanguage.googleapis.com/upload/session"
        assert calls[1][3] == b"wav-data"
        assert "x-goog-api-key" not in {
            key.lower() for key in calls[1][1]
        }
        assert calls[2][2]["input"][1] == {
            "type": "audio",
            "uri": "https://generativelanguage.googleapis.com/files/audio-1",
            "mime_type": "audio/wav",
        }
        assert calls[3][2]["model"] == "gemini-3.8-flash-tts"
        assert calls[3][2]["response_format"] == {"type": "audio"}
        assert calls[3][2]["generation_config"]["speech_config"] == [{"voice": "Kore"}]
        assert calls[4][2]["model"] == "gemini-nano-banana-3"
        assert calls[4][2]["response_format"]["type"] == "image"
        assert calls[2][1]["Api-Revision"] == "2026-05-20"
        assert backend.client.deleted[0][0].endswith("/v1beta/files/audio-1")

    asyncio.run(scenario())
    assert adapter_supports({"backend": "gemini"}, "audio-out")
    assert adapter_supports({"backend": "gemini"}, "image-gen")


def test_gemini_media_rejects_unsupported_native_controls():
    from rama_server.llm.backends import NativeProviderBackend

    backend = NativeProviderBackend.__new__(NativeProviderBackend)
    backend.name, backend.model = "gemini", "gemini-test"
    backend.base_url, backend.api_key = "https://generativelanguage.googleapis.com", "test-key"

    async def scenario():
        with pytest.raises(BackendError, match="does not expose a speed control"):
            await backend.synthesize_speech("hello", speed=1.2)
        with pytest.raises(BackendError, match="supports WAV or PCM"):
            await backend.synthesize_speech("hello", response_format="mp3")
        with pytest.raises(BackendError, match="non-empty file"):
            await backend.transcribe_audio(b"")

    asyncio.run(scenario())


def test_echo_local_backend_regression_streams_and_embeds():
    from rama_server.llm.backends import EchoBackend
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import backend_events, TextDelta, Completed

    backend = EchoBackend()
    messages = [ChatMessage("user", "local engine regression")]
    async def scenario():
        chunks = [chunk async for chunk in backend.stream(
            messages, GenParams(max_new_tokens=64), threading.Event())]
        events = [event async for event in backend_events(
            backend, messages, GenParams(max_new_tokens=64), threading.Event())]
        vectors = await backend.embed(["local engine regression"])
        assert "".join(chunks).find("local engine regression") >= 0
        assert any(isinstance(event, TextDelta) for event in events)
        assert isinstance(events[-1], Completed)
        assert len(vectors) == 1 and len(vectors[0]) == 64
    asyncio.run(scenario())


def test_llamacpp_local_engine_streaming_regression():
    from rama_server.llm.backends import LlamaCppBackend
    from rama_server.llm.base import GenParams

    class FakeLlama:
        def create_chat_completion(self, **kwargs):
            assert kwargs["stream"] is True
            yield {"choices": [{"delta": {"content": "local "}}]}
            yield {"choices": [{"delta": {"content": "gguf"}}]}

    backend = LlamaCppBackend.__new__(LlamaCppBackend)
    backend.model_path = "/models/test.gguf"
    backend._lock = threading.Lock()
    backend.llm = FakeLlama()
    async def scenario():
        chunks = [chunk async for chunk in backend.stream(
            [ChatMessage("user", "hello")], GenParams(), threading.Event())]
        assert chunks == ["local ", "gguf"]
    asyncio.run(scenario())


def test_router_context_window_counts_cached_and_cache_write_tokens():
    from rama_server.llm.backends import EchoBackend
    from rama_server.llm.orchestration import (
        ModelProvider, ModelProviderRegistry, ModelRouter,
    )

    registry = ModelProviderRegistry()
    registry.register(ModelProvider(
        "too-small", EchoBackend(), context_window=104, max_output_tokens=20,
    ))
    registry.register(ModelProvider(
        "fits", EchoBackend(), context_window=105, max_output_tokens=20,
    ))
    request = ModelRouteRequest(
        input_tokens=60, cached_input_tokens=30, cache_write_tokens=5,
        output_tokens=10,
    )
    assert request.context_tokens == 105
    assert [provider.provider_id for provider in ModelRouter(registry).candidates(request)] == ["fits"]


def test_provider_cost_estimates_require_rates_and_use_actual_usage_tokens():
    from rama_server.llm.backends import EchoBackend
    from rama_server.llm.orchestration import (
        ModelProvider, ModelProviderRegistry, ModelRouter,
    )
    from rama_server.llm.contracts import AdapterRequest, Usage

    priced = ModelProvider(
        "priced", EchoBackend(),
        input_cost_per_1k=0.002,
        output_cost_per_1k=0.010,
    )
    request = ModelRouteRequest(input_tokens=1500, output_tokens=500)
    assert priced.estimated_cost(request) == pytest.approx(0.008)

    unpriced = ModelProvider("unpriced", EchoBackend())
    assert unpriced.estimated_cost(request) is None
    registry = ModelProviderRegistry()
    registry.register(priced)
    registry.register(unpriced)
    assert [p.provider_id for p in ModelRouter(registry).candidates(
        ModelRouteRequest(input_tokens=1500, output_tokens=500,
                          max_estimated_cost=0.01))] == ["priced"]

    class UsageBackend:
        name = "openai"
        is_local = False
        def info(self):
            return {"backend": "openai", "model": "priced-test", "loaded": True}
        async def stream_events(self, _request):
            yield Usage(input_tokens=1500, output_tokens=500)
            yield Completed()
        async def close(self):
            return None

    usage_registry = ModelProviderRegistry()
    usage_registry.register(ModelProvider(
        "usage", UsageBackend(), input_cost_per_1k=0.002,
        output_cost_per_1k=0.010))
    router = ModelRouter(usage_registry)
    adapter_request = AdapterRequest(messages=[], params=__import__(
        "rama_server.llm.base", fromlist=["GenParams"]).GenParams())
    async def scenario():
        events = [event async for event in router.stream_events(
            ModelRouteRequest(output_tokens=10), adapter_request,
            threading.Event())]
        usage = next(event for event in events if isinstance(event, Usage))
        assert usage.estimated_cost == pytest.approx(0.008)
        assert usage.cost_source == "configured_rate"
        health = usage_registry.health("usage")
        assert health["input_tokens"] == 1500
        assert health["output_tokens"] == 500
        assert health["estimated_cost"] == pytest.approx(0.008)
    asyncio.run(scenario())

    registry.record_usage("unpriced", 100, 50, None)
    assert registry.health("unpriced")["estimated_cost"] == 0
    assert registry.health("unpriced")["unpriced_usage_records"] == 1


def test_provider_reported_cost_takes_precedence_over_configured_rates():
    from rama_server.llm.orchestration import ModelProvider, ModelProviderRegistry, ModelRouter
    from rama_server.llm.contracts import AdapterRequest, Usage

    class Backend:
        name = "openai"
        is_local = False
        def info(self):
            return {"backend": "openai", "model": "actual-cost", "loaded": True}
        async def stream_events(self, _request):
            yield Usage(input_tokens=1000, output_tokens=1000, estimated_cost=0.006)
            yield Completed()
        async def close(self):
            return None

    registry = ModelProviderRegistry()
    registry.register(ModelProvider(
        "reported", Backend(), input_cost_per_1k=0.002,
        output_cost_per_1k=0.010))
    request = AdapterRequest(messages=[], params=__import__(
        "rama_server.llm.base", fromlist=["GenParams"]).GenParams())
    async def scenario():
        events = [event async for event in ModelRouter(registry).stream_events(
            ModelRouteRequest(output_tokens=10), request, threading.Event())]
        usage = next(event for event in events if isinstance(event, Usage))
        assert usage.estimated_cost == 0.006
        assert usage.cost_source == "provider_reported"
        assert registry.health("reported")["estimated_cost"] == 0.006
    asyncio.run(scenario())



def test_provider_usage_dimensions_are_priced_without_double_counting():
    from rama_server.llm.backends import EchoBackend
    from rama_server.llm.orchestration import ModelProvider, ModelRouteRequest
    from rama_server.llm.contracts import Usage

    provider = ModelProvider(
        "dimension-pricing", EchoBackend(),
        input_cost_per_1k=0.002, output_cost_per_1k=0.010,
        cached_input_cost_per_1k=0.0002,
        cache_write_cost_per_1k=0.003,
        reasoning_cost_per_1k=0.010,
        audio_input_cost_per_1k_units=0.0005,
        image_output_cost_per_unit=0.04,
        video_input_cost_per_second=0.01,
    )
    usage = Usage(
        input_tokens=1000, cached_input_tokens=200, cache_write_tokens=100,
        output_tokens=500, reasoning_tokens=50, total_tokens=1850,
        audio_input_units=1000, image_output_units=2, video_input_seconds=30,
        provider_metadata={"provider": "fixture"},
    )
    cost = provider.estimated_cost(ModelRouteRequest(), usage=usage)
    assert cost == pytest.approx(0.38834)
    assert provider.estimated_cost(ModelRouteRequest(), usage=Usage(
        image_input_units=1)) is None
    with pytest.raises(ValueError, match="cannot be negative"):
        Usage(cached_input_tokens=-1)


def test_transformers_cancellation_reaches_generation_and_allows_next_request(monkeypatch):
    import queue
    import sys
    import time
    import types
    from rama_server.llm.backends import TransformersBackend
    from rama_server.llm.base import GenParams

    finished = threading.Event()

    class StoppingCriteria:
        pass

    class StoppingCriteriaList(list):
        def __call__(self, *args, **kwargs):
            return any(item(*args, **kwargs) for item in self)

    class Streamer:
        def __init__(self, *_args, **_kwargs):
            self.items = queue.Queue()
        def __iter__(self):
            while True:
                item = self.items.get()
                if item is None:
                    return
                yield item
        def end(self):
            self.items.put(None)
        def put_text(self, value):
            self.items.put(value)

    fake_transformers = types.SimpleNamespace(
        StoppingCriteria=StoppingCriteria,
        StoppingCriteriaList=StoppingCriteriaList,
        TextIteratorStreamer=Streamer,
    )
    monkeypatch.setitem(sys.modules, "transformers", fake_transformers)

    class Batch(dict):
        def to(self, _device):
            return self

    class Tokenizer:
        chat_template = None
        def __call__(self, *_args, **_kwargs):
            return Batch(input_ids=[1])
    class Model:
        def __init__(self):
            self.calls = 0
        def generate(self, streamer, stopping_criteria, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                try:
                    while not stopping_criteria(None):
                        time.sleep(0.005)
                finally:
                    finished.set()
                    streamer.end()
            else:
                streamer.put_text("ready")
                streamer.end()

    backend = TransformersBackend.__new__(TransformersBackend)
    backend.model_ref, backend.device = "fake", "cpu"
    backend.tokenizer, backend.model = Tokenizer(), Model()
    backend._lock = threading.Lock()

    async def scenario():
        cancel = threading.Event()
        async def consume():
            return [part async for part in backend.stream(
                [ChatMessage("user", "cancel me")], GenParams(), cancel)]
        task = asyncio.create_task(consume())
        await asyncio.sleep(0.03)
        cancel.set()
        first = await asyncio.wait_for(task, timeout=0.75)
        assert first == []
        assert finished.wait(0.25)
        next_cancel = threading.Event()
        second = [part async for part in backend.stream(
            [ChatMessage("user", "next request")], GenParams(), next_cancel)]
        assert second == ["ready"]
        assert backend.model.calls == 2

    asyncio.run(scenario())


def test_model_profile_rotation_isolation_and_removal(monkeypatch, tmp_path):
    from rama_server.llm import manager as manager_module
    from rama_server.llm.manager import ModelManager

    created = []
    class FakeBackend:
        name = "openai"
        supports_embeddings = False
        is_local = False
        def __init__(self, key):
            self.key = key
            self.closed = False
        def info(self):
            return {"backend": self.name, "model": "profile-model", "loaded": True}
        async def health(self):
            return {"ok": True}
        async def stream(self, *_args):
            if False:
                yield ""
        async def close(self):
            self.closed = True

    def fake_build(_kind, config, *_args):
        backend = FakeBackend(config["api_key"])
        created.append(backend)
        return backend

    monkeypatch.setattr(manager_module, "build_backend", fake_build)
    manager = ModelManager(tmp_path, [])

    async def scenario():
        try:
            await manager.warm_profile("profile-a", "openai", {
                "api_key": "old-key", "model": "profile-model",
                "base_url": "https://provider.test",
            })
            first = manager._profile_backends["profile-a"]
            await manager.warm_profile("profile-a", "openai", {
                "api_key": "rotated-key", "model": "profile-model",
                "base_url": "https://provider.test",
            })
            rotated = manager._profile_backends["profile-a"]
            assert first.closed is True
            assert rotated.key == "rotated-key"

            await manager.warm_profile("profile-b", "openai", {
                "api_key": "other-user-key", "model": "profile-model",
                "base_url": "https://provider.test",
            })
            isolated = manager._profile_backends["profile-b"]
            assert isolated is not rotated

            async with manager.route_profile("profile-a"):
                assert manager.current_backend is rotated
            async with manager.route_profile("profile-b"):
                assert manager.current_backend is isolated

            await manager.remove_profile("profile-a")
            assert rotated.closed is True
            assert manager.provider_registry.get("profile-a") is None
            assert not manager.profile_loaded("profile-a")
            assert manager.profile_health("profile-a") == "not-loaded"
            with pytest.raises(BackendError, match="not warm"):
                async with manager.route_profile("profile-a"):
                    pass
        finally:
            await manager.close()

    asyncio.run(scenario())


def test_credential_rotation_failure_unloads_old_profile_and_removal_is_owner_scoped():
    from types import SimpleNamespace
    from rama_server.llm.base import BackendError
    from rama_server.routers.models import (
        ProviderCredentialBody, remove_provider_credential,
        save_provider_credential,
    )

    class Platform:
        def __init__(self):
            self.saved = None
        def save_provider_credential(self, user_id, provider, base_url, encrypted, suffix):
            self.saved = (user_id, provider, base_url, encrypted, suffix)
            return {"saved": True}
        def delete_provider_credential(self, user_id, provider):
            return True
        def list_profiles(self):
            return [
                {"profile_id": "mine", "owner_id": "user-1", "backend": "openai",
                 "config": {"model": "gpt-test"}},
                {"profile_id": "theirs", "owner_id": "user-2", "backend": "openai",
                 "config": {"model": "gpt-test"}},
                {"profile_id": "other-provider", "owner_id": "user-1", "backend": "gemini",
                 "config": {"model": "gemini-test"}},
            ]

    class Models:
        def __init__(self):
            self.removed = []
        async def warm_profile(self, *_args):
            raise BackendError("new credential rejected")
        async def remove_profile(self, profile_id):
            self.removed.append(profile_id)

    platform = Platform()
    models = Models()
    state = SimpleNamespace(
        platform=platform,
        models=models,
        settings=SimpleNamespace(
            allowed_model_hosts=["*"], secret_key="test-secret-key"),
    )
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    principal = SimpleNamespace(user_id="user-1")

    async def scenario():
        result = await save_provider_credential(
            ProviderCredentialBody(
                provider="openai", base_url="https://api.openai.com/v1",
                api_key="  rotated-secret  "),
            request, principal)
        assert result["saved"] is True
        assert result["warm_errors"] == ["new credential rejected"]
        assert platform.saved[0] == "user-1"
        assert platform.saved[1] == "openai"
        assert platform.saved[4] == "cret"
        assert models.removed == ["mine"]

        removed = await remove_provider_credential("openai", request, principal)
        assert removed == {
            "removed": True, "provider": "openai", "unloaded_profiles": 1}
        assert models.removed == ["mine", "mine"]

    asyncio.run(scenario())


@pytest.mark.parametrize("provider", ["ollama", "openai", "anthropic", "gemini"])
def test_provider_streaming_transport_cancels_pending_sse_reads(provider):
    from rama_server.llm.backends import (
        NativeProviderBackend, OllamaBackend, OpenAICompatBackend,
    )
    from rama_server.llm.base import GenParams

    class Response:
        status_code = 200
        cancelled = False
        async def aiter_lines(self):
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True
            if False:
                yield ""
        async def aread(self):
            return b""

    class StreamContext:
        def __init__(self):
            self.response = Response()
            self.exited = False
        async def __aenter__(self):
            return self.response
        async def __aexit__(self, *_args):
            self.exited = True
            return False

    class Client:
        def stream(self, *_args, **_kwargs):
            self.context = StreamContext()
            return self.context

    if provider == "ollama":
        backend = OllamaBackend.__new__(OllamaBackend)
        backend.model, backend.base_url = "local-test", "http://127.0.0.1:11434"
        backend.keep_alive, backend.client = -1, Client()
    elif provider == "openai":
        backend = OpenAICompatBackend.__new__(OpenAICompatBackend)
        backend.model, backend.base_url, backend.client = (
            "remote-test", "https://provider.test/v1", Client())
    else:
        backend = NativeProviderBackend.__new__(NativeProviderBackend)
        backend.name, backend.model = provider, "native-test"
        backend.base_url, backend.api_key, backend.client = (
            "https://provider.test", "test-key", Client())

    cancellation = threading.Event()
    async def scenario():
        async def consume():
            return [chunk async for chunk in backend.stream(
                [ChatMessage("user", "hello")], GenParams(), cancellation)]
        task = asyncio.create_task(consume())
        await asyncio.sleep(0.02)
        cancellation.set()
        chunks = await asyncio.wait_for(task, timeout=0.5)
        assert chunks == []
        assert backend.client.context.response.cancelled
        assert backend.client.context.exited

    asyncio.run(scenario())


def test_llamacpp_local_stream_stops_after_cancellation():
    from rama_server.llm.backends import LlamaCppBackend
    from rama_server.llm.base import GenParams

    started = threading.Event()
    release = threading.Event()
    class FakeLlama:
        def create_chat_completion(self, **_kwargs):
            yield {"choices": [{"delta": {"content": "first"}}]}
            started.set()
            release.wait(timeout=1)
            yield {"choices": [{"delta": {"content": "late"}}]}

    backend = LlamaCppBackend.__new__(LlamaCppBackend)
    backend.model_path = "/models/test.gguf"
    backend._lock = threading.Lock()
    backend.llm = FakeLlama()
    cancellation = threading.Event()
    async def scenario():
        async def consume():
            return [chunk async for chunk in backend.stream(
                [ChatMessage("user", "hello")], GenParams(), cancellation)]
        task = asyncio.create_task(consume())
        assert await asyncio.to_thread(started.wait, 0.5)
        cancellation.set()
        release.set()
        chunks = await asyncio.wait_for(task, timeout=0.5)
        assert chunks == ["first"]
    asyncio.run(scenario())


def test_rama_engine_local_adapter_normalizes_tokens_and_cancels():
    from types import SimpleNamespace
    from rama_server.llm.backends import RamaEngineBackend
    from rama_server.llm.base import GenParams

    started = threading.Event()
    release = threading.Event()
    class GenerationConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
    class Engine:
        def generate_stream(self, _prompt, _config):
            yield SimpleNamespace(kind="token", text="rama ")
            started.set()
            release.wait(timeout=1)
            yield SimpleNamespace(kind="token", text="late")
        def cancel_generation(self):
            self.cancelled = True

    backend = RamaEngineBackend.__new__(RamaEngineBackend)
    backend._GenerationConfig = GenerationConfig
    backend.engine = Engine()
    backend._lock = threading.Lock()
    cancellation = threading.Event()
    async def scenario():
        async def consume():
            return [chunk async for chunk in backend.stream(
                [ChatMessage("user", "hello")], GenParams(), cancellation)]
        task = asyncio.create_task(consume())
        assert await asyncio.to_thread(started.wait, 0.5)
        cancellation.set()
        release.set()
        chunks = await asyncio.wait_for(task, timeout=0.5)
        assert chunks == ["rama "]
        assert backend.engine.cancelled is True
    asyncio.run(scenario())


def test_local_adapters_do_not_claim_remote_native_tool_or_schema_support():
    from rama_server.llm.capabilities import adapter_supports
    for backend in ("echo", "llamacpp", "transformers", "rama"):
        assert not adapter_supports({"backend": backend}, "tool-use")
        assert not adapter_supports({"backend": backend}, "structured-output")


def test_openai_native_structured_output_event_and_schema_payload():
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest, StructuredOutput

    class Response:
        status_code = 200
        is_error = False
        text = ""
        def json(self):
            return {"choices": [{
                "message": {"content": '{"answer":"42"}'},
                "finish_reason": "stop",
            }], "usage": {"prompt_tokens": 4, "completion_tokens": 2,
                          "total_tokens": 6}}

    class Client:
        async def post(self, path, json):
            self.path, self.payload = path, json
            return Response()

    backend = OpenAICompatBackend.__new__(OpenAICompatBackend)
    backend.model, backend.base_url, backend.client = (
        "test-model", "https://provider.test/v1", Client())
    spec = StructuredOutputSpec(
        name="answer", schema={"type": "object", "required": ["answer"],
                               "properties": {"answer": {"type": "string"}}})
    request = AdapterRequest(
        messages=[ChatMessage("user", "answer")], params=GenParams(),
        response_format=spec)
    async def scenario():
        events = [event async for event in backend.stream_events(request)]
        assert any(isinstance(event, StructuredOutput)
                   and event.value == {"answer": "42"} for event in events)
        assert backend.client.payload["response_format"]["type"] == "json_schema"
        assert backend.client.payload["response_format"]["json_schema"]["schema"]["type"] == "object"
    asyncio.run(scenario())


def test_anthropic_native_structured_output_event_and_schema_payload():
    from rama_server.llm.backends import NativeProviderBackend
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest, StructuredOutput

    class Response:
        status_code = 200
        is_error = False
        text = ""
        def json(self):
            return {
                "content": [{"type": "text", "text": '{"answer":"42"}'}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 5, "output_tokens": 2},
            }

    class Client:
        async def post(self, path, json, headers):
            self.path, self.payload, self.headers = path, json, headers
            return Response()

    backend = NativeProviderBackend.__new__(NativeProviderBackend)
    backend.name, backend.model = "anthropic", "claude-test"
    backend.base_url, backend.api_key, backend.client = (
        "https://api.anthropic.com", "test-key", Client())
    spec = StructuredOutputSpec(
        name="answer", schema={"type": "object", "required": ["answer"],
                               "properties": {"answer": {"type": "string"}}})
    request = AdapterRequest(
        messages=[ChatMessage("user", "answer")], params=GenParams(),
        response_format=spec)
    async def scenario():
        events = [event async for event in backend.stream_events(request)]
        assert any(isinstance(event, StructuredOutput)
                   and event.value == {"answer": "42"} for event in events)
        assert backend.client.payload["output_config"]["format"]["type"] == "json_schema"
        assert backend.client.payload["output_config"]["format"]["schema"]["type"] == "object"
    asyncio.run(scenario())


def test_gemini_native_tool_call_event_and_required_mode_payload():
    from rama_server.llm.backends import NativeProviderBackend
    from rama_server.llm.base import GenParams
    from rama_server.llm.contracts import AdapterRequest

    class Response:
        status_code = 200
        is_error = False
        text = ""
        def json(self):
            return {
                "candidates": [{
                    "content": {"parts": [{
                        "functionCall": {"name": "lookup", "args": {"id": "G1"}}
                    }]},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {"promptTokenCount": 6, "candidatesTokenCount": 2,
                                  "totalTokenCount": 8},
            }

    class Client:
        async def post(self, path, json, headers):
            self.path, self.payload, self.headers = path, json, headers
            return Response()

    backend = NativeProviderBackend.__new__(NativeProviderBackend)
    backend.name, backend.model = "gemini", "gemini-test"
    backend.base_url, backend.api_key, backend.client = (
        "https://generativelanguage.googleapis.com", "test-key", Client())
    tool = ToolDefinition("lookup", "Find a record", {
        "type": "object", "required": ["id"],
        "properties": {"id": {"type": "string"}},
    })
    request = AdapterRequest(
        messages=[ChatMessage("user", "find G1")], params=GenParams(),
        tools=[tool], tool_choice="required")
    async def scenario():
        events = [event async for event in backend.stream_events(request)]
        assert any(isinstance(event, ToolCall)
                   and event.name == "lookup"
                   and event.arguments == {"id": "G1"} for event in events)
        assert backend.client.payload["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
    asyncio.run(scenario())


def test_media_route_exposes_only_native_media_capable_adapters():
    from types import SimpleNamespace
    from rama_server.routers.openai import _supports_media_operation

    for operation in ("transcribe_audio", "synthesize_speech", "generate_image"):
        assert _supports_media_operation(
            SimpleNamespace(name="openai", **{operation: lambda: None}), operation)
        assert _supports_media_operation(
            SimpleNamespace(name="gemini", **{operation: lambda: None}), operation)
        assert not _supports_media_operation(
            SimpleNamespace(name="anthropic", **{operation: lambda: None}), operation)
        assert not _supports_media_operation(
            SimpleNamespace(name="llamacpp", **{operation: lambda: None}), operation)
