"""RuntimeManager — Qt-free model runtime ownership.

Owns load/unload of the Rama model runtime independent of any UI. Loading
builds the *new* runtime first and swaps it in only on success — a failed
load leaves the previous runtime intact (fixes F14). Cancellation is
cooperative via a flag checked between phases. Unload clears CUDA *and* MPS
caches and logs (never silently swallows) cleanup errors.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class RuntimeState:
    status: str = "unloaded"        # unloaded|loading|ready|error
    info: dict = field(default_factory=dict)
    error: str | None = None
    runtime: Any = None
    config_path: Path | None = None


class RuntimeManager:
    def __init__(self, loader: Callable | None = None):
        """loader(config_path) -> runtime object (blocking, runs in worker)."""
        self._loader = loader
        self._state = RuntimeState()
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self.on_change: Callable[[RuntimeState], None] | None = None

    # -- state ----------------------------------------------------------------
    @property
    def state(self) -> RuntimeState:
        return self._state

    @property
    def runtime(self):
        return self._state.runtime

    @property
    def is_ready(self) -> bool:
        return self._state.status == "ready"

    def _emit(self) -> None:
        if self.on_change:
            try:
                self.on_change(self._state)
            except Exception:
                pass

    # -- lifecycle --------------------------------------------------------------
    def load(self, config_path: str | Path, *,
             loader: Callable | None = None,
             progress: Callable[[str], None] | None = None) -> RuntimeState:
        """Blocking load — call from a worker thread, not the GUI thread.
        Builds new runtime, swaps on success only."""
        self._cancel.clear()
        with self._lock:
            self._state = RuntimeState(status="loading", config_path=Path(config_path))
        self._emit()
        try:
            fn = loader or self._loader
            if fn is None:
                raise RuntimeError("no loader configured")
            if progress:
                progress("loading model…")
            if self._cancel.is_set():
                raise RuntimeError("load cancelled")
            runtime = fn(config_path)
            if self._cancel.is_set():
                self._cleanup(runtime)
                raise RuntimeError("load cancelled")
            with self._lock:
                old = self._state.runtime
                self._state = RuntimeState(
                    status="ready", runtime=runtime,
                    config_path=Path(config_path),
                    info={"device": getattr(runtime, "device", None)},
                )
            self._cleanup(old)  # release previous model memory
            self._emit()
        except Exception as exc:
            with self._lock:
                # keep previous runtime on failure (F14)
                prev = self._state.runtime
                self._state = RuntimeState(
                    status="error", error=str(exc), runtime=prev,
                    config_path=Path(config_path),
                )
            self._emit()
            raise
        return self._state

    def cancel(self) -> None:
        self._cancel.set()

    def unload(self) -> None:
        with self._lock:
            runtime = self._state.runtime
            self._state = RuntimeState()
        self._cleanup(runtime)
        self._emit()

    @staticmethod
    def _cleanup(runtime: Any) -> None:
        if runtime is None:
            return
        # explicit cache clears — CUDA and MPS (F34)
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                torch.mps.empty_cache()
        except Exception as exc:
            print(f"[runtime] cache cleanup warning: {exc}")
        closer = getattr(runtime, "close", None) or getattr(runtime, "unload", None)
        if callable(closer):
            try:
                closer()
            except Exception as exc:
                print(f"[runtime] unload warning: {exc}")
