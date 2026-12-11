from __future__ import annotations

import asyncio
import json
import socket
import time

import pytest

from rama_server.llm import vision_manager as vision_manager_module
from rama_server.llm.vision_manager import VisionManager
from rama_server.settings import load_settings


def _settings(tmp_path, *, enabled=True):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "vision": {
            "enabled": enabled,
            "helper": {
                "model_path": "missing.gguf",
                "projector_path": "missing.mmproj",
            },
        },
    }))
    return load_settings(path, tmp_path)


class _Provider:
    def __init__(self, *, available=False, fail_analysis=False):
        self.available = available
        self.fail_analysis = fail_analysis
        self.closed = False

    async def health(self):
        return {"ok": self.available, "error": None if self.available else "offline"}

    async def analyze(self, *_args):
        if self.fail_analysis:
            raise RuntimeError("analysis failed")
        return "description"

    async def close(self):
        self.closed = True


def test_vision_manager_start_is_nonblocking(tmp_path):
    class SlowProvider(_Provider):
        async def health(self):
            await asyncio.Event().wait()

    manager = VisionManager(_settings(tmp_path), provider=SlowProvider())
    manager.HEALTH_TIMEOUT = 60

    async def scenario():
        started = time.monotonic()
        manager.start()
        assert time.monotonic() - started < 0.1
        await asyncio.sleep(0)
        assert manager.snapshot()["state"] == "starting"
        await manager.close()

    asyncio.run(scenario())


def test_manager_does_not_spawn_when_an_unhealthy_external_process_owns_the_port(tmp_path):
    manager = VisionManager(_settings(tmp_path), provider=_Provider())
    manager._vision_port_is_free = lambda: False
    manager.STARTUP_DELAYS = ()

    async def scenario():
        manager.start()
        await asyncio.sleep(0.01)
        snapshot = manager.snapshot()
        assert snapshot["state"] == "degraded"
        assert "port 8080 is occupied" in snapshot["error"]
        assert snapshot["managed"] is False
        await manager.close()

    asyncio.run(scenario())


def test_vision_port_check_matches_the_configured_loopback_family(tmp_path):
    settings = _settings(tmp_path)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        settings.vision_port = listener.getsockname()[1]
        manager = VisionManager(settings, provider=_Provider())
        assert manager._vision_port_is_free() is False

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        settings.vision_port = listener.getsockname()[1]
    assert manager._vision_port_is_free() is True


def test_healthy_external_vision_service_is_reused_without_being_managed(tmp_path, monkeypatch):
    manager = VisionManager(_settings(tmp_path), provider=_Provider(available=True))
    monkeypatch.setattr(manager, "_spawn_server",
                        lambda: pytest.fail("must not spawn over a healthy external service"))

    async def scenario():
        manager.start()
        await asyncio.sleep(0.01)
        assert manager.snapshot()["state"] == "ready"
        assert manager.snapshot()["managed"] is False
        await manager.close()

    asyncio.run(scenario())


def test_manager_terminates_only_the_child_process_it_started(tmp_path, monkeypatch):
    class Process:
        pid = 123
        returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    process = Process()
    provider = _Provider()
    manager = VisionManager(_settings(tmp_path), provider=provider)
    manager.STARTUP_DELAYS = (0,)
    monkeypatch.setattr(manager, "_vision_port_is_free", lambda: True)
    monkeypatch.setattr(vision_manager_module, "vision_server_command",
                        lambda _settings: ["/fake/llama-server"])
    monkeypatch.setattr(vision_manager_module.subprocess, "Popen",
                        lambda *_args, **_kwargs: process)

    async def scenario():
        manager.start()
        await asyncio.sleep(0.01)
        assert manager.snapshot()["managed"] is True
        await manager.close()
        assert process.returncode == 0

    asyncio.run(scenario())


def test_vision_analysis_failures_open_the_circuit_breaker(tmp_path):
    provider = _Provider(available=True, fail_analysis=True)
    manager = VisionManager(_settings(tmp_path), provider=provider)
    manager._state = "ready"

    async def scenario():
        for _ in range(manager.FAILURE_THRESHOLD):
            with pytest.raises(RuntimeError, match="analysis failed"):
                await manager.run(b"image", "image/png", "Describe")
        assert manager.snapshot()["state"] == "degraded"
        with pytest.raises(RuntimeError, match="Local vision is degraded"):
            await manager.run(b"image", "image/png", "Describe")
        await manager.close()

    asyncio.run(scenario())


def test_disabled_vision_is_reported_without_creating_a_provider(tmp_path):
    manager = VisionManager(_settings(tmp_path, enabled=False))
    assert manager.snapshot()["state"] == "disabled"
    assert manager.provider is None

    asyncio.run(manager.close())
