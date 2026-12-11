from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from rama_server.llm.base import (ChatMessage, ImagePart, TextPart,
                                  anthropic_content, gemini_content, has_images,
                                  message_images, message_text, openai_content,
                                  serialize_message)
from rama_server.llm.vision import LocalVisionProvider
from rama_server.llm.vision_server import vision_server_command


def test_vision_server_command_uses_configured_assets_and_port(tmp_path, monkeypatch):
    model = tmp_path / "vision.gguf"
    projector = tmp_path / "vision.mmproj"
    model.touch()
    projector.touch()
    settings = type("VisionSettings", (), {
        "vision_model_path": model,
        "vision_projector_path": projector,
        "vision_port": 8123,
    })()
    monkeypatch.setattr("rama_server.llm.vision_server.shutil.which", lambda _name: "/bin/llama-server")

    assert vision_server_command(settings) == [
        "/bin/llama-server", "-m", str(model), "--mmproj", str(projector),
        "--image-min-tokens", "64", "--image-max-tokens", "64",
        "--host", "127.0.0.1", "--port", "8123", "--ctx-size", "2048",
        "--n-predict", "512",
    ]


def test_real_llama_server_smoke_when_local_model_is_available(tmp_path):
    """Exercise the real local GGUF server; skips with the missing prerequisite."""
    server = os.environ.get("RAMA_TEST_LLAMA_SERVER") or shutil.which("llama-server")
    repo_root = Path(__file__).resolve().parents[1]
    model = Path(os.environ.get("RAMA_TEST_VISION_MODEL", repo_root.parent / "default_vision/default.gguf"))
    projector = Path(os.environ.get("RAMA_TEST_VISION_PROJECTOR", repo_root.parent / "default_vision/default.mmproj"))
    if not server:
        pytest.skip("llama-server is unavailable; install llama.cpp or set RAMA_TEST_LLAMA_SERVER")
    if not model.is_file() or not projector.is_file():
        pytest.skip("local vision GGUF/projector absent; set RAMA_TEST_VISION_MODEL and RAMA_TEST_VISION_PROJECTOR")

    image_path = repo_root / "tests/fixtures/multimodal/known-image.png"
    image = image_path.read_bytes()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    server_log = (tmp_path / "llama-server.log").open("w+")
    process = subprocess.Popen(
        [server, "-m", str(model), "--mmproj", str(projector), "--image-min-tokens", "64",
         "--image-max-tokens", "64", "--host", "127.0.0.1", "--port", str(port)],
        stdout=server_log, stderr=subprocess.STDOUT,
    )

    async def scenario():
        provider = LocalVisionProvider(f"http://127.0.0.1:{port}", "local-smolvlm-test", timeout=90)
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    server_log.flush()
                    raise RuntimeError(f"llama-server exited early ({process.returncode}):\n{Path(server_log.name).read_text()}")
                if (await provider.health()).get("ok"):
                    started = time.perf_counter()
                    answer = await provider.analyze(image, "image/png", "What is the dominant color of the square? Answer with one color.")
                    elapsed = time.perf_counter() - started
                    assert "red" in answer.casefold(), f"Expected the known red square answer, got: {answer!r}"
                    print(f"real llama-server image QA passed in {elapsed:.3f}s: {answer}")
                    return
                await asyncio.sleep(0.25)
            server_log.flush()
            raise TimeoutError(f"llama-server did not become healthy within 90s:\n{Path(server_log.name).read_text()}")
        finally:
            await provider.close()

    try:
        asyncio.run(scenario())
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        server_log.close()


def test_local_vision_posts_image_and_question_to_local_openai_compatible_server():
    async def scenario():
        seen = {}
        async def handler(request: httpx.Request) -> httpx.Response:
            seen.update(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {"content": "A red square."}}]})
        provider = LocalVisionProvider("http://vision.test", "test-model")
        await provider.client.aclose()
        provider.client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://vision.test")
        result = await provider.analyze(b"png-bytes", "image/png", "What is shown?")
        assert result == "A red square."
        content = seen["messages"][0]["content"]
        assert content[0]["text"] == "What is shown?"
        assert content[1]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(b"png-bytes").decode()
        await provider.close()
    asyncio.run(scenario())


def test_local_vision_health_reports_server_status():
    async def scenario():
        provider = LocalVisionProvider("http://vision.test", "test-model")
        await provider.client.aclose()
        async def handler(_request):
            return httpx.Response(200, json={"status": "ok"})
        provider.client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://vision.test")
        assert (await provider.health())["ok"]
        await provider.close()
    asyncio.run(scenario())


def test_local_vision_rejects_empty_or_non_image_payload():
    async def scenario():
        provider = LocalVisionProvider("http://vision.test", "test-model")
        for image, mime, expected in [(b"", "image/png", "empty"), (b"x", "text/plain", "media type")]:
            try:
                await provider.analyze(image, mime, "question")
            except ValueError as exc:
                assert expected in str(exc)
            else:
                raise AssertionError("expected image validation error")
        await provider.close()
    asyncio.run(scenario())


def test_chat_message_string_and_parts_helpers_and_provider_converters():
    legacy = ChatMessage("user", "hello")
    assert serialize_message(legacy) == {"role": "user", "content": "hello"}
    assert message_text(legacy) == "hello" and not has_images(legacy)
    image = ImagePart("image", "image/png", "aGVsbG8=", "att-1", 10, 20)
    mixed = ChatMessage("user", [TextPart("text", "look"), image])
    assert message_text(mixed) == "look"
    assert message_images(mixed) == [image] and has_images(mixed)
    assert openai_content(mixed)[1]["image_url"]["url"] == "data:image/png;base64,aGVsbG8="
    assert anthropic_content(mixed)[1]["source"]["media_type"] == "image/png"
    assert gemini_content(mixed)[1]["inline_data"]["data"] == "aGVsbG8="
    assert serialize_message(ChatMessage("assistant", []))["content"] == []
