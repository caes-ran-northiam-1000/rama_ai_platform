from __future__ import annotations

import asyncio
import logging
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from ..settings import Settings
from .vision import LocalVisionProvider
from .vision_server import vision_server_command

log = logging.getLogger("rama.vision")
VisionState = Literal["starting", "ready", "degraded", "disabled"]


class VisionManager:
    """Owns local vision health, startup, recovery, and process cleanup."""

    HEALTH_TIMEOUT = 1.5
    HEALTH_INTERVAL = 30.0
    RECOVERY_COOLDOWN = 30.0
    FAILURE_THRESHOLD = 3
    STARTUP_DELAYS = (0.5, 1.0, 2.0, 4.0, 8.0, 8.0)

    def __init__(self, settings: Settings, provider: Any | None = None):
        self.settings = settings
        self.enabled = bool(settings.vision_enabled)
        self.provider = provider
        self._injected_provider = provider is not None
        self._state: VisionState = "starting" if self.enabled else "disabled"
        self._task: asyncio.Task | None = None
        self._process: subprocess.Popen | None = None
        self._log_handle = None
        self._closed = False
        self._last_error: str | None = None
        self._consecutive_failures = 0
        self._next_retry_at = 0.0

    def start(self) -> None:
        if not self.enabled or (self._task and not self._task.done()):
            return
        self._closed = False
        self._state = "starting"
        self._task = asyncio.create_task(self._supervise(), name="rama-vision-manager")

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "state": self._state,
            "ok": self._state == "ready",
            "managed": bool(self._process and self._process.poll() is None),
            "error": self._last_error,
            "consecutive_failures": self._consecutive_failures,
            "next_retry_in": max(0.0, self._next_retry_at - time.monotonic()),
        }

    async def run(self, image: bytes, mime_type: str, question: str) -> str:
        if self._state != "ready" or self.provider is None:
            detail = f": {self._last_error}" if self._last_error else ""
            raise RuntimeError(f"Local vision is {self._state}{detail}")
        try:
            result = await self.provider.analyze(image, mime_type, question)
        except Exception as exc:
            self._record_failure(exc)
            raise
        self._consecutive_failures = 0
        self._last_error = None
        return result

    async def close(self) -> None:
        self._closed = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        try:
            if self.provider is not None:
                await self.provider.close()
        finally:
            process = self._process
            try:
                if process is not None and process.poll() is None:
                    await asyncio.to_thread(self._terminate, process)
            finally:
                self._process = None
                self._close_log()
                if not self._injected_provider:
                    self.provider = None

    async def _supervise(self) -> None:
        while not self._closed:
            try:
                await self._attempt_start_or_recover()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("vision supervision attempt failed")
                self._mark_degraded(f"{type(exc).__name__}: {exc}")
            delay = (
                max(0.0, self._next_retry_at - time.monotonic())
                if self._next_retry_at
                else self.HEALTH_INTERVAL
            )
            await asyncio.sleep(delay)
            if (self._state == "degraded"
                    and time.monotonic() < self._next_retry_at):
                continue

    async def _attempt_start_or_recover(self) -> None:
        healthy, error = await self._probe()
        if healthy:
            self._mark_ready()
            return
        self._last_error = error

        if self._state == "ready":
            self._record_failure_text(error)
            if self._consecutive_failures < self.FAILURE_THRESHOLD:
                self._next_retry_at = time.monotonic() + min(2 ** self._consecutive_failures, 5)
                return
            self._mark_degraded(error)
            return

        if self._process is not None and self._process.poll() is not None:
            code = self._process.returncode
            self._process = None
            self._close_log()
            error = f"Vision server exited with code {code}: {error}"
            self._last_error = error

        if self._process is None and not self._spawn_server():
            self._mark_degraded(self._last_error or error)
            return

        for delay in self.STARTUP_DELAYS:
            await asyncio.sleep(delay)
            if self._closed:
                return
            if self._process is not None and self._process.poll() is not None:
                code = self._process.returncode
                self._process = None
                self._close_log()
                error = f"Vision server exited with code {code}"
                self._last_error = error
                break
            healthy, error = await self._probe()
            if healthy:
                self._mark_ready()
                return
            self._last_error = error
        self._mark_degraded(self._last_error or error)

    async def _probe(self) -> tuple[bool, str]:
        if not self.enabled:
            return False, "Vision provider is disabled."
        try:
            if self.provider is None:
                self.provider = LocalVisionProvider(
                    self.settings.vision_url, self.settings.vision_model)
            result = await asyncio.wait_for(self.provider.health(), timeout=self.HEALTH_TIMEOUT)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        if result.get("ok"):
            return True, ""
        return False, str(result.get("error") or "Vision health check failed.")

    def _spawn_server(self) -> bool:
        host = urlparse(self.settings.vision_url).hostname
        if host not in {"127.0.0.1", "localhost", "::1"}:
            self._last_error = "Configured vision endpoint is external; Rama will not manage its process."
            return False
        if not self._vision_port_is_free():
            self._last_error = (
                f"Vision port {self.settings.vision_port} is occupied by an unhealthy or external process; "
                "Rama will not manage it."
            )
            return False
        try:
            command = vision_server_command(self.settings)
        except FileNotFoundError as exc:
            self._last_error = str(exc)
            return False

        log_path = self.settings.data_root / "logs" / "vision-server.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_handle = log_path.open("a", encoding="utf-8")
            self._process = subprocess.Popen(
                command, stdout=self._log_handle, stderr=subprocess.STDOUT)
        except OSError as exc:
            self._close_log()
            self._last_error = f"Could not start local vision server: {exc}"
            return False
        log.info("started managed vision server pid=%s port=%s",
                 self._process.pid, self.settings.vision_port)
        return True

    def _vision_port_is_free(self) -> bool:
        ipv6 = urlparse(self.settings.vision_url).hostname == "::1"
        family = socket.AF_INET6 if ipv6 else socket.AF_INET
        host = "::1" if ipv6 else "127.0.0.1"
        try:
            with socket.socket(family, socket.SOCK_STREAM) as listener:
                listener.bind((host, int(self.settings.vision_port)))
        except (OSError, OverflowError):
            return False
        return True

    def _record_failure(self, exc: Exception) -> None:
        self._record_failure_text(f"{type(exc).__name__}: {exc}")

    def _record_failure_text(self, error: str) -> None:
        self._consecutive_failures += 1
        self._last_error = error
        if self._consecutive_failures >= self.FAILURE_THRESHOLD:
            self._mark_degraded(error)

    def _mark_ready(self) -> None:
        self._state = "ready"
        self._last_error = None
        self._consecutive_failures = 0
        self._next_retry_at = 0.0

    def _mark_degraded(self, error: str) -> None:
        self._state = "degraded"
        self._last_error = error
        self._consecutive_failures = max(self._consecutive_failures, self.FAILURE_THRESHOLD)
        self._next_retry_at = time.monotonic() + self.RECOVERY_COOLDOWN
        log.warning("vision provider degraded; retrying after %.0fs: %s",
                    self.RECOVERY_COOLDOWN, error)

    def _close_log(self) -> None:
        if self._log_handle is not None:
            self._log_handle.close()
            self._log_handle = None

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
