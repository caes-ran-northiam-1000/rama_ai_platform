"""rama-runtime daemon — owns the model runtime across processes.

One daemon holds the loaded model; Config Me, the webapp and RCS become
clients instead of each loading their own copy. Speaks a tiny JSON-line
protocol over a Unix socket (fallback TCP localhost).

Commands (one JSON object per line, response one JSON object per line):
  {"cmd":"ping"}                     -> {"pong":true,...}
  {"cmd":"status"}                    -> {"status":"ready|loading|unloaded|error", ...}
  {"cmd":"load","config":"path"}      -> {"status":"ready"|"error","error":...}
  {"cmd":"unload"}                    -> {"status":"unloaded"}
  {"cmd":"generate","prompt":..., "config":{...}} -> {"text":..., "info":{...}}
  {"cmd":"generate_stream",...}       -> NDJSON token/done/error events
  {"cmd":"cancel","id"?:...}          -> {"status":"cancelling"|"nothing_to_cancel"}
  {"cmd":"clients"}                   -> {"clients":[...]}
  {"cmd":"kick","client":"id"}       -> {"kicked":"id"}
  {"cmd":"stats"}                     -> counters + RSS
  {"cmd":"config"}                    -> active config snapshot
  {"cmd":"runtime"}                   -> runtime introspection
  {"cmd":"snapshot"}                  -> status+stats+clients+config+runtime
  {"cmd":"shutdown"}                  -> graceful unload + server stop

Requests may carry "id"/"req_id"; responses and stream events echo it back.

Start:  python -m rama_slm.runtime_daemon [--socket PATH] [--tcp PORT]
Default socket: <project>/runtime/rama-runtime.sock
Endpoint override for all clients: RAMA_RUNTIME_ENDPOINT=unix:PATH|tcp:PORT|PATH
"""
from __future__ import annotations

import argparse
import atexit
import gc
import json
import os
import socket
import socketserver
import struct
import sys
import threading
import time
import uuid
from pathlib import Path as _P
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOCK = PROJECT_ROOT / "runtime" / "rama-runtime.sock"

# -- protocol limits / policy ----------------------------------------------
MAX_LINE = 4 * 1024 * 1024          # 4 MiB per request line
IDLE_TIMEOUT_S = 300.0              # close connections idle this long
MAX_CONNECTIONS = 64
MAX_INFLIGHT = 8                    # concurrent requests per daemon
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT = 0
GEN_LOCK_WAIT_S = 60.0              # how long load/unload wait for a generation
LOAD_QUEUE_TIMEOUT_S = 0.001        # loads are never queued: busy instead
HTTP_VERBS = (b"GET ", b"POST ", b"PUT ", b"HEAD ", b"OPTIONS ", b"DELETE ",
              b"PATCH ", b"CONNECT ", b"TRACE ")
WRITE_CMDS = {"load", "unload", "kick", "shutdown", "models.load",
              "models.unload", "models.register", "models.remove"}
# Read-only/health commands: counted separately, not written to the JSONL log.
QUIET_CMDS = {"ping", "status", "stats", "clients", "snapshot", "config",
              "runtime", "hello", "models", "count_tokens", "tokenize",
              "metrics"}
PROTOCOL_VERSION = 2
CAPABILITIES = [
    "ping", "status", "load", "unload", "generate", "generate_stream",
    "cancel", "clients", "kick", "stats", "config", "runtime", "snapshot",
    "shutdown", "hello", "models", "count_tokens", "tokenize", "embed",
    "metrics",
]
_LOG_MAX_BYTES = 5 * 1024 * 1024
_CONN_SEM = threading.BoundedSemaphore(MAX_CONNECTIONS)


def _token_path() -> Path:
    return _P.home() / ".rama" / "runtime_token"


def _auth_token() -> str | None:
    tok = os.environ.get("RAMA_RUNTIME_TOKEN", "").strip()
    if tok:
        return tok
    try:
        return _token_path().read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


DEFAULT_TCP_PORT = 17654


def _endpoint(root: Path | None = None, tcp_port: int | None = None):
    """Resolve (kind, value): unix Path | tcp int | npipe str.
    On Windows the default is localhost TCP — AF_UNIX is unreliable there."""
    if tcp_port:
        return ("tcp", int(tcp_port))
    env = os.environ.get("RAMA_RUNTIME_ENDPOINT", "").strip()
    if env:
        if env.startswith("tcp:"):
            return ("tcp", int(env.split(":", 1)[1]))
        if env.startswith("unix:"):
            return ("unix", Path(env.split(":", 1)[1]))
        if env.startswith("npipe:"):
            return ("npipe", env.split(":", 1)[1] or r"\\.\pipe\rama-runtime")
        if env.isdigit():
            return ("tcp", int(env))
        return ("unix", Path(env))
    if sys.platform == "win32":
        return ("tcp", DEFAULT_TCP_PORT)
    return ("unix", socket_path(root))


# -- daemon core ------------------------------------------------------------
class _Daemon:
    def __init__(self, loader=None):
        self._state_lock = threading.RLock()
        self._gen_lock = threading.Lock()     # one generation at a time
        self._load_lock = threading.Lock()    # one load at a time
        self._active_lock = threading.Lock()
        self._active: dict[str, threading.Event] = {}   # req_id -> cancel
        self._cancel = threading.Event()      # in-flight load cancel
        self._loading = False
        self._runtime = None                  # whatever loader returns
        self._config = None                   # config that produced runtime
        self._config_source = None            # file path or "inline"
        self._loader = loader                 # injectable for tests
        self._state = {"status": "unloaded", "model_state": "none",
                       "runtime_present": False, "config_path": None,
                       "config_source": None, "error": None,
                       "last_error": None, "last_load_error": None,
                       "busy": False, "active_requests": 0}
        # Named model slots. "default" keeps the legacy single-runtime
        # behaviour; extra slots come from models.register/models.load.
        self._slots: dict[str, dict] = {}
        self._slot_lock = threading.Lock()

    # -- loader: reuse the same orchestrator path Config Me uses -------------
    def _load(self, config):
        return (self._loader or _load_runtime)(config)

    # -- slots --------------------------------------------------------------
    def _slot(self, name: str | None) -> dict:
        """Uniform slot record; 'default'/None maps to the legacy fields."""
        name = name or "default"
        if name == "default":
            return {"name": "default", "runtime": self._runtime,
                    "config": self._config, "source": self._config_source,
                    "state": "ready" if self._runtime is not None else "none",
                    "loaded_at": getattr(self, "_default_loaded_at", None),
                    "last_used": getattr(self, "_default_last_used", 0.0),
                    "est_mem": getattr(self, "_default_est_mem", None),
                    "pinned": getattr(self, "_default_pinned", False),
                    "idle_ttl_s": getattr(self, "_default_idle_ttl", None),
                    "error": None, "alias": None, "_default": True}
        with self._slot_lock:
            return self._slots.get(name) or {
                "name": name, "runtime": None, "config": None,
                "source": None, "state": "none", "loaded_at": None,
                "last_used": 0.0, "est_mem": None, "pinned": False,
                "idle_ttl_s": None, "error": None, "alias": name}

    def _slot_store(self, name: str, **fields) -> dict:
        name = name or "default"
        if name == "default":
            for k, v in fields.items():
                if k == "runtime":
                    self._runtime = v
                elif k == "config":
                    self._config = v
                elif k == "source":
                    self._config_source = v
                elif k == "loaded_at":
                    self._default_loaded_at = v
                elif k == "last_used":
                    self._default_last_used = v
                elif k == "est_mem":
                    self._default_est_mem = v
                elif k == "pinned":
                    self._default_pinned = v
                elif k == "idle_ttl_s":
                    self._default_idle_ttl = v
            return self._slot(name)
        with self._slot_lock:
            slot = self._slots.setdefault(name, {
                "name": name, "runtime": None, "config": None,
                "source": None, "state": "none", "loaded_at": None,
                "last_used": 0.0, "est_mem": None, "pinned": False,
                "idle_ttl_s": None, "error": None, "alias": name})
            slot.update(fields)
            return dict(slot)

    def _slot_runtime(self, name: str | None):
        return self._slot(name).get("runtime")

    def _slot_touch(self, name: str | None) -> None:
        self._slot_store(name or "default", last_used=time.time())

    def slots_snapshot(self) -> list[dict]:
        out = []
        for name in ["default"] + sorted(self._slots):
            s = self._slot(name)
            if s.get("state") == "none" and name != "default":
                continue
            out.append({"name": name, "alias": s.get("alias"),
                        "state": s.get("state"), "source": s.get("source"),
                        "loaded_at": s.get("loaded_at"),
                        "last_used": s.get("last_used"),
                        "est_mem_bytes": s.get("est_mem"),
                        "pinned": s.get("pinned"),
                        "idle_ttl_s": s.get("idle_ttl_s"),
                        "error": s.get("error"),
                        "runtime_present": s.get("runtime") is not None})
        return out

    def status(self):
        with self._state_lock:
            st = dict(self._state)
            st["runtime_present"] = self._runtime is not None
            with self._active_lock:
                st["active_requests"] = len(self._active)
            st["busy"] = bool(self._active) or self._loading
            st["slots"] = self.slots_snapshot()
            return st

    def _memory_gate(self, config) -> str | None:
        """Pre-flight: refuse loads that cannot fit, evict LRU slots first.
        Returns an error string or None."""
        est = _estimate_mem_bytes(config)
        if not est:
            return None
        try:
            import psutil
            vm = psutil.virtual_memory()
            avail, total = vm.available, vm.total
        except Exception:
            return None
        gib = 1024 ** 3
        if est > avail * 0.9:
            return (f"insufficient memory: model needs ~{est / gib:.1f} GiB, "
                    f"{avail / gib:.1f} GiB available")
        budget = total * 0.85
        used = sum((s.get("est_mem") or 0) for s in self.slots_snapshot()
                   if s.get("runtime_present"))
        if used + est > budget:
            self._evict_lru(used + est - budget)
        return None

    def _evict_lru(self, needed_bytes: float) -> None:
        """Unload coldest unpinned named slots until `needed_bytes` freed."""
        candidates = sorted(
            (s for s in self.slots_snapshot()
             if s["name"] != "default" and s.get("runtime_present")
             and not s.get("pinned")),
            key=lambda s: s.get("last_used") or 0)
        freed = 0.0
        for s in candidates:
            if freed >= needed_bytes:
                break
            try:
                self._unload_named(s["name"])
            except Exception:
                continue
            freed += s.get("est_mem_bytes") or 0

    def load(self, config_path: str | dict, req_id: str | None = None,
             slot: str | None = None, alias: str | None = None,
             pinned: bool | None = None, idle_ttl_s: float | None = None):
        if slot and slot != "default":
            return self._load_named(slot, config_path, alias=alias,
                                    pinned=bool(pinned) if pinned is not None
                                    else False,
                                    idle_ttl_s=idle_ttl_s)
        gate = self._memory_gate(config_path)
        if gate:
            return {"status": "error", "code": "insufficient_memory",
                    "error": gate}
        if not self._load_lock.acquire(blocking=False):
            return {"status": "error", "code": "busy",
                    "error": "another load is already in progress"}
        self._cancel.clear()
        source = (str(config_path) if isinstance(config_path, (str, Path))
                  else "inline")
        try:
            with self._state_lock:
                self._loading = True
                serving = self._runtime is not None
                self._state = {"status": "ready" if serving else "loading",
                               "model_state": "loading",
                               "runtime_present": serving,
                               "config_path": source, "config_source": source,
                               "error": None, "last_error": self._state.get("last_error"),
                               "last_load_error": None,
                               "busy": True, "active_requests": self._state.get("active_requests", 0)}
            try:
                runtime, cfg = self._load(config_path)
            except Exception as exc:
                with self._state_lock:
                    serving = self._runtime is not None
                    self._state = {
                        "status": "ready" if serving else "error",
                        "model_state": "ready" if serving else "failed",
                        "runtime_present": serving,
                        "config_path": source, "config_source": source,
                        "error": None if serving else str(exc),
                        "last_error": str(exc),
                        "last_load_error": str(exc),
                        "busy": bool(self._active),
                        "active_requests": len(self._active)}
                return {"status": "error", "code": "load_failed",
                        "error": str(exc), "config_path": source,
                        "runtime_kept": serving}
            if self._cancel.is_set():
                self._cleanup(runtime)
                raise RuntimeError("load cancelled")
            with self._state_lock:
                old = self._runtime
                self._runtime = runtime
                self._config = cfg
                self._config_source = source
                self._state = {"status": "ready", "model_state": "ready",
                               "runtime_present": True,
                               "config_path": source, "config_source": source,
                               "error": None,
                               "last_error": self._state.get("last_error"),
                               "last_load_error": None,
                               "busy": bool(self._active),
                               "active_requests": len(self._active)}
            # Wait for any in-flight generation before freeing the old runtime
            # (llama.cpp contexts must not be closed mid-decode).
            if old is not None:
                if self._gen_lock.acquire(timeout=GEN_LOCK_WAIT_S):
                    try:
                        self._cleanup(old)
                    finally:
                        self._gen_lock.release()
                else:
                    threading.Thread(target=self._cleanup, args=(old,),
                                     daemon=True).start()
            return {"status": "ready", "config_path": source}
        except Exception as exc:
            with self._state_lock:
                serving = self._runtime is not None
                self._state = {
                    "status": "ready" if serving else "error",
                    "model_state": "ready" if serving else "failed",
                    "runtime_present": serving,
                    "config_path": source, "config_source": source,
                    "error": None if serving else str(exc),
                    "last_error": str(exc),
                    "last_load_error": str(exc),
                    "busy": bool(self._active),
                    "active_requests": len(self._active)}
            return {"status": "error", "code": "load_failed",
                    "error": str(exc), "config_path": source,
                    "runtime_kept": serving}
        finally:
            self._loading = False
            with self._state_lock:
                self._state["busy"] = bool(self._active) or self._loading
                self._state["active_requests"] = len(self._active)
            self._load_lock.release()

    def unload(self, slot: str | None = None):
        if slot and slot != "default":
            return self._unload_named(slot)
        if self._loading:
            return {"status": "error", "code": "busy",
                    "error": "a load is in progress"}
        if not self._gen_lock.acquire(timeout=GEN_LOCK_WAIT_S):
            return {"status": "error", "code": "busy",
                    "error": "a generation is in progress"}
        try:
            with self._state_lock:
                runtime = self._runtime
                self._runtime = None
                self._config = None
                self._config_source = None
                self._state = {"status": "unloaded", "model_state": "none",
                               "runtime_present": False, "config_path": None,
                               "config_source": None, "error": None,
                               "last_error": self._state.get("last_error"),
                               "last_load_error": self._state.get("last_load_error"),
                               "busy": bool(self._active),
                               "active_requests": len(self._active)}
        finally:
            self._gen_lock.release()
        # Safe to close now: generations hold _gen_lock while using the runtime.
        self._cleanup(runtime)
        return {"status": "unloaded"}

    # -- named slots (registry) ---------------------------------------------
    def _load_named(self, name: str, config_path, alias=None,
                    pinned=False, idle_ttl_s=None):
        gate = self._memory_gate(config_path)
        if gate:
            return {"status": "error", "code": "insufficient_memory",
                    "error": gate, "slot": name}
        if not self._load_lock.acquire(blocking=False):
            return {"status": "error", "code": "busy", "slot": name,
                    "error": "another load is already in progress"}
        self._cancel.clear()
        source = (str(config_path) if isinstance(config_path, (str, Path))
                  else "inline")
        self._slot_store(name, state="loading", source=source, error=None,
                         alias=alias or name, pinned=pinned,
                         idle_ttl_s=idle_ttl_s)
        try:
            runtime, cfg = self._load(config_path)
            if self._cancel.is_set():
                self._cleanup(runtime)
                raise RuntimeError("load cancelled")
            old = self._slot(name).get("runtime")
            est = _estimate_mem_bytes(cfg) or _estimate_mem_bytes(config_path)
            self._slot_store(name, runtime=runtime, config=cfg, source=source,
                             state="ready", loaded_at=time.time(),
                             last_used=time.time(), est_mem=est, error=None)
            if old is not None:
                if self._gen_lock.acquire(timeout=GEN_LOCK_WAIT_S):
                    try:
                        self._cleanup(old)
                    finally:
                        self._gen_lock.release()
                else:
                    threading.Thread(target=self._cleanup, args=(old,),
                                     daemon=True).start()
            return {"status": "ready", "slot": name, "config_path": source}
        except Exception as exc:
            serving = self._slot(name).get("runtime") is not None
            self._slot_store(name, state="ready" if serving else "failed",
                             error=str(exc))
            return {"status": "error", "code": "load_failed", "slot": name,
                    "error": str(exc), "runtime_kept": serving}
        finally:
            self._load_lock.release()

    def _unload_named(self, name: str):
        slot = self._slot(name)
        runtime = slot.get("runtime")
        if runtime is not None:
            if not self._gen_lock.acquire(timeout=GEN_LOCK_WAIT_S):
                return {"status": "error", "code": "busy", "slot": name,
                        "error": "a generation is in progress"}
            try:
                self._slot_store(name, runtime=None, config=None,
                                 source=None, state="none", loaded_at=None,
                                 est_mem=None)
            finally:
                self._gen_lock.release()
            self._cleanup(runtime)
        else:
            self._slot_store(name, state="none", runtime=None, config=None,
                             source=None, loaded_at=None, est_mem=None)
        return {"status": "unloaded", "slot": name}

    def config(self, slot: str | None = None):
        s = self._slot(slot)
        if s.get("config") is None:
            return {"loaded": False, "source": None, "config": None,
                    "slot": s.get("name")}
        return {"loaded": True, "source": s.get("source"), "slot": s.get("name"),
                "config": json.loads(json.dumps(s["config"]))}

    def runtime_info(self, slot: str | None = None):
        rt = self._slot_runtime(slot)
        if rt is None:
            return {"loaded": False, "slot": (slot or "default")}
        info = {"loaded": True, "type": type(rt).__name__,
                "slot": (slot or "default")}
        for name in ("info", "model_info", "get_model_info"):
            fn = getattr(rt, name, None)
            if callable(fn):
                try:
                    details = fn()
                except Exception as exc:
                    info["inspect_error"] = str(exc)
                    continue
                if details:
                    info["details"] = details
                    break
        return info

    def snapshot(self):
        return {
            "daemon_status": self.status(),
            "stats": _stats_snapshot(),
            "clients": _clients_snapshot(),
            "config": self.config(),
            "runtime": self.runtime_info(),
        }

    def count_tokens(self, text: str):
        """Exact token count when the runtime exposes tokenize(); otherwise
        a clearly-marked estimate."""
        with self._state_lock:
            rt = self._runtime
        tok = getattr(rt, "tokenize", None) if rt is not None else None
        if callable(tok):
            try:
                ids = tok(text)
                return {"tokens": len(ids), "exact": True,
                        "ids": ids if len(ids) <= 4096 else ids[:4096]}
            except Exception as exc:
                return {"error": str(exc), "code": "internal"}
        # Fallback estimate (~4 chars/token) — flagged as inexact.
        return {"tokens": max(1, len(text) // 4), "exact": False}

    def embed(self, inputs):
        """Passthrough to runtime.embed() when the backend supports it."""
        with self._state_lock:
            rt = self._runtime
        if rt is None:
            return {"error": "no model loaded", "code": "no_model"}
        fn = getattr(rt, "embed", None)
        if not callable(fn):
            return {"error": "runtime does not support embeddings",
                    "code": "unsupported"}
        try:
            out = fn(inputs)
            return {"embeddings": out}
        except Exception as exc:
            return {"error": str(exc), "code": "internal"}

    def cancel(self, req_id: str | None = None):
        """Cancel in-flight generations (all, or one request id) and any
        in-progress load. Returns an honest status."""
        with self._active_lock:
            ids = [req_id] if req_id else list(self._active)
            hit = [i for i in ids if i in self._active]
            for i in hit:
                self._active[i].set()
        load_hit = False
        if self._loading and not hit:
            self._cancel.set()
            load_hit = True
        if hit or load_hit:
            return {"status": "cancelling", "ids": hit, "load": load_hit}
        return {"status": "nothing_to_cancel"}

    # -- generation ---------------------------------------------------------
    def _gen_events(self, prompt: str, config: dict | None, req_id: str,
                    slot: str | None = None):
        """Yield {"type":"token"|"done"|"error", ...}; serialized via _gen_lock."""
        cfg = config or {}
        timeout = float(cfg.get("queue_timeout_s") or GEN_LOCK_WAIT_S)
        if not self._gen_lock.acquire(timeout=max(timeout, 0.001)):
            yield {"type": "error", "code": "busy",
                   "error": "another generation is in progress"}
            return
        ev = threading.Event()
        with self._active_lock:
            self._active[req_id] = ev
        try:
            rt = self._slot_runtime(slot)
            if rt is not None:
                self._slot_touch(slot)
            if rt is None:
                yield {"type": "error", "code": "no_model",
                       "error": "no model loaded"}
                return
            streamer = getattr(rt, "generate_stream", None)
            if callable(streamer):
                try:
                    for tok in streamer(prompt, cfg, cancel=ev):
                        if ev.is_set():
                            yield {"type": "done", "finish_reason": "cancelled",
                                   "info": getattr(rt, "last_info", {}) or {}}
                            return
                        if tok:
                            yield {"type": "token", "text": tok}
                    finish = "cancelled" if ev.is_set() else "stop"
                    yield {"type": "done", "finish_reason": finish,
                           "info": getattr(rt, "last_info", {}) or {}}
                except Exception as exc:
                    if ev.is_set():
                        yield {"type": "done", "finish_reason": "cancelled",
                               "info": getattr(rt, "last_info", {}) or {}}
                    else:
                        yield {"type": "error", "code": _error_code(exc),
                               "error": str(exc)}
                return
            gen = getattr(rt, "generate", None) or getattr(rt, "chat", None)
            if not callable(gen):
                yield {"type": "error", "code": "unsupported",
                       "error": "runtime does not support generate"}
                return
            try:
                out = gen(prompt, cfg)
                text = out if isinstance(out, str) else str(out)
                info = getattr(rt, "last_info", {}) or {}
                if isinstance(out, dict):
                    info = {**info, **{k: v for k, v in out.items()
                                       if k not in ("choices",)}}
                finish = "cancelled" if ev.is_set() else "stop"
                if text:
                    yield {"type": "token", "text": text}
                yield {"type": "done", "finish_reason": finish, "info": info}
            except Exception as exc:
                if ev.is_set():
                    yield {"type": "done", "finish_reason": "cancelled",
                           "info": getattr(rt, "last_info", {}) or {}}
                else:
                    yield {"type": "error", "code": _error_code(exc),
                           "error": str(exc)}
        finally:
            with self._active_lock:
                self._active.pop(req_id, None)
            self._gen_lock.release()

    def generate(self, prompt: str, config: dict | None = None,
                 req_id: str | None = None, slot: str | None = None):
        """Non-streaming generate: consumes the event stream internally so
        cancellation and serialization behave identically."""
        rid = req_id or uuid.uuid4().hex[:8]
        parts: list[str] = []
        info: dict = {}
        error = None
        code = None
        finish = None
        for ev in self._gen_events(prompt, config, rid, slot=slot):
            t = ev.get("type")
            if t == "token":
                parts.append(str(ev.get("text", "")))
            elif t == "done":
                finish = ev.get("finish_reason")
                info = ev.get("info") or {}
            elif t == "error":
                error = ev.get("error")
                code = ev.get("code")
        if error:
            resp = {"error": error}
            if code:
                resp["code"] = code
            return resp
        resp = {"text": "".join(parts), "info": info}
        if finish:
            resp["finish_reason"] = finish
        return resp

    def generate_stream(self, prompt: str, config: dict | None = None,
                        req_id: str | None = None, slot: str | None = None):
        """Yield {"type":"token"|"done"|"error", ...} events."""
        rid = req_id or uuid.uuid4().hex[:8]
        yield from self._gen_events(prompt, config, rid, slot=slot)

    @staticmethod
    def _cleanup(runtime):
        if runtime is None:
            return
        closer = getattr(runtime, "close", None) or getattr(runtime, "unload", None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass
        gc.collect()
        # Only touch torch caches if torch is already loaded — importing it
        # here would cost seconds and hundreds of MB for GGUF-only daemons.
        if "torch" in sys.modules:
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                    torch.mps.empty_cache()
            except Exception:
                pass


DAEMON = _Daemon()


class _GgufRuntime:
    """Minimal runtime for .gguf models via llama_cpp.

    generate(prompt, config) -> text ; generate_stream(prompt, config,
    cancel=None) -> token strings. Sets .last_info with finish_reason and
    token usage after each call. ``config`` may include: max_new_tokens,
    max_tokens, temperature, top_p, top_k, repetition_penalty, stop (list),
    seed, n_ctx, and "messages" (chat completions path).
    """

    def __init__(self, model_path: str, n_ctx: int = 8192,
                 runtime_opts: dict | None = None):
        import llama_cpp
        self.model_path = str(model_path)
        self.n_ctx = int(n_ctx)
        opts = runtime_opts or {}
        kwargs = {"model_path": model_path, "n_ctx": n_ctx,
                  "n_gpu_layers": int(opts.get("n_gpu_layers", -1)),
                  "verbose": False}
        for key in ("n_threads", "n_batch", "seed", "flash_attn", "mlock",
                    "use_mmap"):
            if opts.get(key) is not None:
                kwargs[key] = opts[key]
        self._llm = llama_cpp.Llama(**kwargs)
        from .model.engines.llama_cpp import disable_template_thinking
        disable_template_thinking(self._llm)
        self.last_info: dict = {}

    def tokenize(self, text: str) -> list:
        """Exact token ids via llama_cpp (used by count_tokens/tokenize)."""
        out = self._llm.tokenize(str(text).encode("utf-8"), add_bos=False)
        return [int(t) for t in out]

    def info(self) -> dict:
        return {"backend": "gguf", "model_path": self.model_path,
                "n_ctx": self.n_ctx}

    def close(self) -> None:
        closer = getattr(self._llm, "close", None)
        if callable(closer):
            closer()

    # -- shared sampling config -------------------------------------------
    @staticmethod
    def _sample_kwargs(cfg: dict) -> dict:
        kw = {
            "max_tokens": int(cfg.get("max_new_tokens") or cfg.get("max_tokens") or 512),
            "temperature": float(cfg.get("temperature", 0.7)),
            "top_p": float(cfg.get("top_p", 0.9)),
            "top_k": int(cfg.get("top_k", 40)),
            "repeat_penalty": float(cfg.get("repetition_penalty", 1.0)),
        }
        stops = [str(s) for s in (cfg.get("stop") or []) if str(s)]
        # Default role markers cover common chat templates; per-request
        # "stop" entries are always honored.
        stops += ["<|im_end|>", "<|eot_id|>", "</s>"]
        kw["stop"] = stops
        if cfg.get("seed") is not None:
            kw["seed"] = int(cfg["seed"])
        return kw

    def generate(self, prompt: str, config: dict | None = None) -> str:
        cfg = config or {}
        messages = cfg.get("messages")
        if isinstance(messages, list) and messages:
            kw = self._sample_kwargs(cfg)
            kw.pop("stop", None)
            if cfg.get("stop"):
                kw["stop"] = [str(s) for s in cfg["stop"] if str(s)]
            out = self._llm.create_chat_completion(messages=messages, **kw)
            choice = (out.get("choices") or [{}])[0]
            self.last_info = {"finish_reason": choice.get("finish_reason"),
                              "usage": out.get("usage"),
                              "backend": "gguf-chat"}
            return str((choice.get("message") or {}).get("content") or "")
        out = self._llm(prompt, **self._sample_kwargs(cfg))
        choice = (out.get("choices") or [{}])[0] if isinstance(out, dict) else {}
        self.last_info = {"finish_reason": choice.get("finish_reason"),
                          "usage": out.get("usage") if isinstance(out, dict) else None,
                          "backend": "gguf"}
        return str(choice.get("text") or "")

    def generate_stream(self, prompt: str, config: dict | None = None,
                        cancel=None):
        """Real token streaming via llama_cpp stream=True."""
        cfg = config or {}
        messages = cfg.get("messages")
        n_tokens = 0
        finish_reason = None
        usage = None
        if isinstance(messages, list) and messages:
            kw = self._sample_kwargs(cfg)
            kw.pop("stop", None)
            if cfg.get("stop"):
                kw["stop"] = [str(s) for s in cfg["stop"] if str(s)]
            stream = self._llm.create_chat_completion(
                messages=messages, stream=True, **kw)
            for chunk in stream:
                if cancel is not None and cancel.is_set():
                    finish_reason = "cancelled"
                    break
                choice = (chunk.get("choices") or [{}])[0]
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                if chunk.get("usage"):
                    usage = chunk["usage"]
                text = ((choice.get("delta") or {}).get("content") or "")
                if text:
                    n_tokens += 1
                    yield text
        else:
            stream = self._llm(prompt, stream=True,
                               **self._sample_kwargs(cfg))
            for chunk in stream:
                if cancel is not None and cancel.is_set():
                    finish_reason = "cancelled"
                    break
                choice = (chunk.get("choices") or [{}])[0]
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                if chunk.get("usage"):
                    usage = chunk["usage"]
                text = choice.get("text") or ""
                if text:
                    n_tokens += 1
                    yield text
        self.last_info = {"finish_reason": finish_reason or "stop",
                          "completion_tokens": n_tokens or None,
                          "usage": usage,
                          "backend": "gguf-chat" if isinstance(messages, list)
                          and messages else "gguf"}


class _WorkerRuntime:
    """Supervisor shim: the real model lives in a child process
    (rama_slm.runtime_worker) so a llama.cpp crash/OOM cannot take the
    daemon down. Speaks JSON-lines over stdin/stdout pipes."""

    def __init__(self, config: dict, load_timeout: float = 900.0):
        import queue
        import subprocess
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "rama_slm.runtime_worker"],
            cwd=str(PROJECT_ROOT), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1)
        self.pid = self._proc.pid
        self._q: "queue.Queue" = queue.Queue()
        self._reader_dead = threading.Event()
        self._req_lock = threading.Lock()   # one in-flight request at a time
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()
        try:
            resp = self._request({"cmd": "load", "config": config},
                                 timeout=load_timeout)
        except Exception:
            self.close()
            raise
        if resp.get("status") != "ready":
            err = RuntimeError(resp.get("error") or "worker load failed")
            self.close()
            raise err
        self.last_info: dict = {}

    def _pump(self):
        try:
            for line in self._proc.stdout:
                line = line.strip()
                if line:
                    try:
                        self._q.put(json.loads(line))
                    except ValueError:
                        pass
        except Exception:
            pass
        self._reader_dead.set()
        self._q.put({"type": "error", "error": "worker died",
                     "code": "internal"})

    def _read_line(self, timeout: float) -> dict:
        ev = self._q.get(timeout=timeout)
        if not isinstance(ev, dict):
            raise RuntimeError("worker returned non-JSON")
        return ev

    def _request(self, cmd: dict, timeout: float = 660.0) -> dict:
        line = json.dumps(cmd, ensure_ascii=False) + "\n"
        try:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise RuntimeError(f"worker pipe closed: {exc}")
        return self._read_line(timeout)

    def info(self) -> dict:
        return {"backend": "worker-process", "pid": self.pid}

    def _alive(self) -> bool:
        return self._proc.poll() is None and not self._reader_dead.is_set()

    def generate(self, prompt: str, config: dict | None = None):
        with self._req_lock:
            resp = self._request({"cmd": "generate", "prompt": prompt,
                                  "config": config or {}}, timeout=660)
        if resp.get("error"):
            raise RuntimeError(resp["error"])
        self.last_info = resp.get("info") or {}
        return resp.get("text", "")

    def generate_stream(self, prompt: str, config: dict | None = None,
                        cancel=None):
        """Yield token strings; forwards worker events, honors cancel by
        sending a cancel command and draining to the terminal event."""
        with self._req_lock:
            cmd = {"cmd": "generate_stream", "prompt": prompt,
                   "config": config or {}}
            try:
                self._proc.stdin.write(
                    json.dumps(cmd, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise RuntimeError(f"worker pipe closed: {exc}")
            cancel_sent = False
            while True:
                try:
                    ev = self._read_line(timeout=660)
                except Exception as exc:
                    raise RuntimeError(f"worker stream failed: {exc}")
                if cancel is not None and cancel.is_set() and not cancel_sent:
                    try:
                        self._proc.stdin.write(
                            json.dumps({"cmd": "cancel"}) + "\n")
                        self._proc.stdin.flush()
                    except OSError:
                        pass
                    cancel_sent = True
                etype = ev.get("type")
                if etype == "token":
                    if not (cancel is not None and cancel.is_set()):
                        yield ev.get("text", "")
                elif etype == "done":
                    self.last_info = ev.get("info") or {}
                    return
                elif etype == "error":
                    raise RuntimeError(ev.get("error") or "worker error")

    def tokenize(self, text: str):
        with self._req_lock:
            resp = self._request({"cmd": "count_tokens", "text": text},
                                 timeout=30)
        if "error" in resp:
            raise RuntimeError(resp["error"])
        return [0] * int(resp.get("tokens") or 0)  # count only; ids n/a

    def embed(self, inputs):
        with self._req_lock:
            resp = self._request({"cmd": "embed", "inputs": inputs},
                                 timeout=120)
        if "error" in resp:
            raise RuntimeError(resp["error"])
        return resp.get("embeddings")

    def close(self) -> None:
        try:
            if self._alive():
                self._proc.stdin.write(
                    json.dumps({"cmd": "shutdown"}) + "\n")
                self._proc.stdin.flush()
                self._proc.wait(timeout=10)
        except Exception:
            pass
        try:
            if self._proc.poll() is None:
                self._proc.terminate()
                self._proc.wait(timeout=5)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass


def _isolation_mode(config) -> str:
    """'process' | 'inprocess' — config daemon.isolation or env override."""
    env = os.environ.get("RAMA_DAEMON_ISOLATION", "").strip().lower()
    if env in ("process", "inprocess", "in-process", "worker"):
        return "process" if env in ("process", "worker") else "inprocess"
    if isinstance(config, dict):
        mode = str(((config.get("daemon") or {}).get("isolation"))
                   or "").strip().lower()
        if mode in ("process", "worker", "inprocess", "in-process"):
            return "process" if mode in ("process", "worker") else "inprocess"
    return "inprocess"


def _config_base_dir(cfg_path) -> Path:
    """Base for relative paths inside a config file.

    Canonical configs live in ``<repo>/config/`` while path values remain
    repository-root relative, so ``config/config.json`` must resolve
    ``default_model/...`` against the repo root rather than ``config/``.
    """
    p = Path(cfg_path).resolve()
    if p.parent.name == "config" and p.parent.parent == PROJECT_ROOT:
        return PROJECT_ROOT
    return p.parent


def _load_runtime(config) -> tuple:
    """Build the runtime for a config dict OR a config file path.

    Supports the orchestrator path (transformers/safetensors) and a direct
    GGUF backend so RCS-loaded models can live in the daemon too.
    """
    from rama_slm.cli import load_config
    cfg_path = None
    if isinstance(config, (str, Path)):
        cfg_path = str(config)
        cfg = load_config(cfg_path)
    else:
        cfg = dict(config or {})
        cfg_path = cfg.get("_config_path")
    # Worker-process isolation: the model runs in a child process so a
    # native crash/OOM cannot take the daemon (and its socket) down.
    if _isolation_mode(cfg) == "process":
        return _WorkerRuntime(cfg), cfg
    # Reject structurally invalid configs before touching model memory.
    try:
        from rama_slm.config_schema import validate_config
        errors, _warnings = validate_config(cfg)
        if errors:
            raise ValueError("invalid config: " + "; ".join(errors[:5]))
    except ValueError:
        raise
    except Exception:
        pass  # validator unavailable/broken must not block loads
    model = cfg.get("model") or {}
    backend = str(model.get("backend") or "").lower()
    path = str(model.get("path") or "")
    if path and not Path(path).is_absolute() and cfg_path:
        # Canonical config lives in <repo>/config but paths stay repo-relative.
        path = str((_config_base_dir(cfg_path) / path))
    if backend in ("gguf", "llama_cpp") or path.lower().endswith(".gguf"):
        if not path:
            raise ValueError("gguf backend requires model.path")
        gen = cfg.get("generation") or {}
        n_ctx = int(gen.get("context_length") or 8192)
        opts = dict(model.get("runtime") or {})
        return _GgufRuntime(path, n_ctx=n_ctx, runtime_opts=opts), cfg
    # default: full orchestrator path
    from rama_slm.cli import _make_orchestrator
    # knowledge_store may be a directory — point at the .jsonl inside it
    _ks = (cfg.get("paths") or {}).get("knowledge_store")
    if _ks and Path(_ks).is_dir():
        _jsonl = next(Path(_ks).glob("*.jsonl"), None)
        if _jsonl is not None:
            cfg.setdefault("paths", {})["knowledge_store"] = str(_jsonl)
    # Materialize the (possibly patched) cfg for the orchestrator, then
    # always remove the temp file — it may contain absolute paths/secrets.
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".json", prefix="rama_cfg_")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f)
        ocfg = load_config(tmp)
        # Keep the original config location so relative paths inside the
        # config resolve against the real file, not the temp dir.
        if cfg_path:
            ocfg["_config_path"] = str(Path(cfg_path).resolve())
        orch = _make_orchestrator(ocfg)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return getattr(orch, "runtime", orch), cfg


# -- connected-client registry ---------------------------------------------
CLIENTS: dict[str, dict] = {}
_CLIENTS_LOCK = threading.Lock()


def _peer_creds(sock) -> dict:
    """Best-effort peer credentials: {"uid","pid"} for unix sockets."""
    creds: dict = {}
    # Linux: SO_PEERCRED -> struct ucred {pid, uid, gid}
    try:
        if sys.platform.startswith("linux"):
            buf = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                  struct.calcsize("3i"))
            pid, uid, _gid = struct.unpack("3i", buf)
            creds.update(pid=pid, uid=uid)
            return creds
    except Exception:
        pass
    # macOS/BSD: LOCAL_PEERCRED -> struct xucred {u32 version, u32 uid, ...}
    try:
        if sys.platform == "darwin":
            sol_local = getattr(socket, "SOL_LOCAL", 0)
            local_peercred = getattr(socket, "LOCAL_PEERCRED", 1)
            buf = sock.getsockopt(sol_local, local_peercred, 128)
            uid = struct.unpack_from("I", buf, 4)[0]
            creds["uid"] = uid
            local_peerpid = getattr(socket, "LOCAL_PEERPID", 2)
            try:
                creds["pid"] = struct.unpack("i", sock.getsockopt(
                    sol_local, local_peerpid, 4))[0]
            except Exception:
                pass
            return creds
    except Exception:
        pass
    return creds


def _peer_uid_ok(sock) -> bool:
    """Unix-socket peers must belong to the daemon's user."""
    try:
        creds = _peer_creds(sock)
    except Exception:
        return True   # cannot determine -> rely on 0600 socket perms
    uid = creds.get("uid")
    return uid is None or uid == os.getuid()


def _proc_name(pid) -> str | None:
    if not pid:
        return None
    try:
        import psutil
        return psutil.Process(int(pid)).name()
    except Exception:
        return None


def _register_client(handler, is_tcp: bool = False) -> str:
    cid = uuid.uuid4().hex[:8]
    creds = {}
    try:
        creds = _peer_creds(handler.request)
    except Exception:
        pass
    with _CLIENTS_LOCK:
        CLIENTS[cid] = {"addr": str(getattr(handler, "client_address", "?")),
                        "transport": "tcp" if is_tcp else "unix",
                        "uid": creds.get("uid"), "pid": creds.get("pid"),
                        "proc": _proc_name(creds.get("pid")),
                        "connected_at": time.time(), "last_seen": time.time(),
                        "cmds": 0, "last_cmd": None, "client_id": None,
                        "name": None, "kick": threading.Event(),
                        "sock": handler.request}
    return cid


def _unregister_client(cid: str) -> None:
    with _CLIENTS_LOCK:
        CLIENTS.pop(cid, None)


def _client_seen(cid: str, req: dict) -> None:
    if not isinstance(req, dict):
        req = {}
    cmd = str(req.get("cmd") or "?")
    with _CLIENTS_LOCK:
        c = CLIENTS.get(cid)
        if c is not None:
            c["last_seen"] = time.time()
            c["cmds"] = int(c.get("cmds", 0)) + 1
            c["last_cmd"] = cmd
            if req.get("client_id") is not None:
                c["client_id"] = str(req.get("client_id"))[:80]
            if req.get("client_name") is not None:
                c["name"] = str(req.get("client_name"))[:80]


def _clients_snapshot() -> list[dict]:
    with _CLIENTS_LOCK:
        return [{"id": k, "addr": v["addr"], "transport": v.get("transport"),
                 "uid": v.get("uid"), "pid": v.get("pid"),
                 "proc": v.get("proc"),
                 "connected_at": v["connected_at"],
                 "last_seen": v["last_seen"], "cmds": v["cmds"],
                 "last_cmd": v.get("last_cmd"), "client_id": v.get("client_id"),
                 "name": v.get("name")} for k, v in CLIENTS.items()]


_LOG_PATH = _P.home() / ".rama" / "logs" / "runtime_daemon.jsonl"
_STATS = {"requests": 0, "errors": 0, "polls": 0, "generations": 0,
          "gen_ms": 0.0, "started": time.time(), "last_error": None}
_STATS_LOCK = threading.Lock()
_SERVER = None


def _current_rss_mb() -> float | None:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
    except Exception:
        pass
    try:
        import resource
        raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
        return round(raw / divisor, 1)
    except Exception:
        return None


def _peak_rss_mb() -> float | None:
    try:
        import resource
        raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
        return round(raw / divisor, 1)
    except Exception:
        return None


def _stats_snapshot() -> dict:
    with _STATS_LOCK:
        stats = dict(_STATS)
    with _CLIENTS_LOCK:
        n_clients = len(CLIENTS)
    generations = max(1, int(stats["generations"]))
    st = DAEMON.status()
    return {"uptime_s": round(time.time() - stats["started"], 1),
            "status": st.get("status"), "model_state": st.get("model_state"),
            "runtime_present": st.get("runtime_present"),
            "busy": st.get("busy"),
            "config_path": st.get("config_path"),
            "config_source": st.get("config_source"),
            "clients": n_clients,
            "requests": stats["requests"], "errors": stats["errors"],
            "polls": stats["polls"],
            "generations": stats["generations"],
            "avg_gen_ms": round(stats["gen_ms"] / generations, 1),
            "rss_mb": _current_rss_mb(), "peak_rss_mb": _peak_rss_mb(),
            "last_error": stats.get("last_error")}


def _log_request(cmd: str, resp: dict, elapsed_ms: float) -> None:
    """Single accounting/logging point — called once per request."""
    with _STATS_LOCK:
        if cmd in QUIET_CMDS:
            _STATS["polls"] += 1
            return
        _STATS["requests"] += 1
        if "error" in resp:
            _STATS["errors"] += 1
            _STATS["last_error"] = {"ts": time.time(), "cmd": cmd,
                                    "error": str(resp.get("error"))[:500]}
        if cmd in ("generate", "generate_stream"):
            _STATS["generations"] += 1
            _STATS["gen_ms"] += elapsed_ms
    try:
        _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            if _LOG_PATH.exists() and _LOG_PATH.stat().st_size > _LOG_MAX_BYTES:
                _LOG_PATH.replace(_LOG_PATH.with_name(
                    _LOG_PATH.name + ".1"))
        except OSError:
            pass
        entry = {"ts": time.time(), "cmd": cmd, "ok": "error" not in resp,
                 "ms": round(elapsed_ms, 1)}
        if "error" in resp:
            entry["error"] = str(resp.get("error"))[:500]
        with _LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _estimate_mem_bytes(config) -> int | None:
    """Rough resident-memory estimate for a config (GGUF file size x1.15).
    None when the size can't be determined cheaply."""
    try:
        cfg = config
        if isinstance(config, (str, Path)):
            from rama_slm.cli import load_config
            cfg = load_config(str(config))
        if not isinstance(cfg, dict):
            return None
        path = str((cfg.get("model") or {}).get("path") or "")
        if not path.lower().endswith(".gguf"):
            return None
        p = Path(path)
        if not p.is_absolute() and cfg.get("_config_path"):
            p = _config_base_dir(cfg["_config_path"]) / p
        if not p.is_file():
            return None
        return int(p.stat().st_size * 1.15)
    except Exception:
        return None


# -- model registry (aliases persisted to ~/.rama/models.json) --------------
_REGISTRY_PATH = _P.home() / ".rama" / "models.json"


def _registry_load() -> dict:
    try:
        data = json.loads(_REGISTRY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("aliases"), dict):
            return data
    except Exception:
        pass
    return {"aliases": {}}


def _registry_save(data: dict) -> None:
    try:
        _REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
        _REGISTRY_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def _registry_list() -> list[dict]:
    return [{"alias": k, **v} for k, v in _registry_load()["aliases"].items()]


def _registry_register(alias: str, config, pinned=False, idle_ttl_s=None):
    alias = str(alias or "").strip()
    if not alias or len(alias) > 80:
        return {"error": "alias must be 1-80 chars"}
    if not isinstance(config, (str, dict)):
        return {"error": "config must be a path string or object"}
    data = _registry_load()
    data["aliases"][alias] = {"config": config, "pinned": bool(pinned),
                              "idle_ttl_s": idle_ttl_s}
    _registry_save(data)
    return {"registered": alias}


def _registry_remove(alias: str):
    data = _registry_load()
    if data["aliases"].pop(str(alias), None) is None:
        return {"error": f"no alias {alias!r}"}
    _registry_save(data)
    return {"removed": alias}


def _registry_get(alias: str):
    return _registry_load()["aliases"].get(str(alias))


def _janitor_tick() -> None:
    """Unload named slots idle past their TTL (unless pinned)."""
    for s in DAEMON.slots_snapshot():
        ttl = s.get("idle_ttl_s")
        if (s["name"] != "default" and s.get("runtime_present")
                and ttl and not s.get("pinned")
                and (s.get("last_used") or 0) + float(ttl) < time.time()):
            try:
                DAEMON._unload_named(s["name"])
            except Exception:
                pass


def _start_janitor(interval: float = 30.0) -> None:
    def loop():
        while True:
            time.sleep(interval)
            try:
                _janitor_tick()
            except Exception:
                pass
    threading.Thread(target=loop, daemon=True).start()


def _error_code(exc: Exception) -> str:
    """Map an exception to a structured protocol error code."""
    msg = str(exc).lower()
    if "context" in msg and ("exceed" in msg or "overflow" in msg
                             or "too long" in msg or "n_ctx" in msg):
        return "context_overflow"
    if "memory" in msg or "oom" in msg or "out of memory" in msg:
        return "out_of_memory"
    if "cancel" in msg:
        return "cancelled"
    return "internal"


def _models_snapshot() -> list[dict]:
    """Loaded model slots — registry/slot aware."""
    out = []
    for s in DAEMON.slots_snapshot():
        if not s.get("runtime_present"):
            continue
        info = DAEMON.runtime_info(s["name"])
        details = info.get("details") or {}
        entry = {"id": s["name"], "alias": s.get("alias") or s["name"],
                 "state": s.get("state"), "slot": s["name"],
                 "backend": details.get("backend") or info.get("type"),
                 "config_source": s.get("source"),
                 "est_mem_bytes": s.get("est_mem_bytes"),
                 "pinned": s.get("pinned"),
                 "idle_ttl_s": s.get("idle_ttl_s"),
                 "last_used": s.get("last_used")}
        for k in ("model_path", "n_ctx", "quant", "arch"):
            if details.get(k):
                entry[k] = details[k]
        out.append(entry)
    return out


def _metrics_text() -> str:
    """Prometheus-style metrics for the /metrics endpoint."""
    s = _stats_snapshot()
    st = DAEMON.status()
    lines = [
        "# HELP rama_uptime_seconds Daemon uptime",
        "# TYPE rama_uptime_seconds gauge",
        f"rama_uptime_seconds {s.get('uptime_s', 0)}",
        "# HELP rama_requests_total Non-quiet requests served",
        "# TYPE rama_requests_total counter",
        f"rama_requests_total {s.get('requests', 0)}",
        "# HELP rama_errors_total Request errors",
        "# TYPE rama_errors_total counter",
        f"rama_errors_total {s.get('errors', 0)}",
        "# HELP rama_polls_total Read-only poll commands",
        "# TYPE rama_polls_total counter",
        f"rama_polls_total {s.get('polls', 0)}",
        "# HELP rama_generations_total Generations served",
        "# TYPE rama_generations_total counter",
        f"rama_generations_total {s.get('generations', 0)}",
        "# HELP rama_avg_gen_ms Average generation latency",
        "# TYPE rama_avg_gen_ms gauge",
        f"rama_avg_gen_ms {s.get('avg_gen_ms', 0)}",
        "# HELP rama_clients Connected clients",
        "# TYPE rama_clients gauge",
        f"rama_clients {s.get('clients', 0)}",
        "# HELP rama_model_loaded Whether a model runtime is present",
        "# TYPE rama_model_loaded gauge",
        f"rama_model_loaded {1 if st.get('runtime_present') else 0}",
        "# HELP rama_busy Whether the daemon is busy",
        "# TYPE rama_busy gauge",
        f"rama_busy {1 if st.get('busy') else 0}",
    ]
    if s.get("rss_mb") is not None:
        lines += ["# HELP rama_rss_mb Resident memory",
                  "# TYPE rama_rss_mb gauge",
                  f"rama_rss_mb {s['rss_mb']}"]
    return "\n".join(lines) + "\n"


def _handle(line: str, client_id: str | None = None) -> dict:
    """Dispatch one request line. Never logs — _serve_connection owns
    accounting so each request is counted exactly once."""
    try:
        req = json.loads(line)
    except ValueError:
        return {"error": "invalid JSON"}
    if not isinstance(req, dict):
        return {"error": "request must be a JSON object"}
    cmd = req.get("cmd")
    req_id = req.get("id") or req.get("req_id")

    def _tag(resp: dict) -> dict:
        if req_id is not None and isinstance(resp, dict):
            resp["id"] = req_id
        return resp

    try:
        if cmd == "ping":
            return _tag({"pong": True, "ts": time.time(),
                         "proto": PROTOCOL_VERSION,
                         "status": DAEMON.status().get("status")})
        if cmd in ("hello", "handshake") or req.get("op") == "hello":
            client = req.get("client") if isinstance(req.get("client"), dict) else {}
            return _tag({"op": "hello", "proto": PROTOCOL_VERSION,
                         "server": {"version": PROTOCOL_VERSION,
                                    "pid": os.getpid(),
                                    "started": _STATS["started"]},
                         "caps": list(CAPABILITIES),
                         "limits": {"max_line": MAX_LINE,
                                    "idle_timeout_s": IDLE_TIMEOUT_S,
                                    "max_connections": MAX_CONNECTIONS,
                                    "max_inflight": MAX_INFLIGHT},
                         "client": {"id": client.get("id"),
                                    "name": client.get("name"),
                                    "pid": client.get("pid")}})
        if cmd == "status":
            return _tag(DAEMON.status())
        if cmd == "load":
            cfg = req.get("config")
            return _tag(DAEMON.load(
                cfg if isinstance(cfg, dict) else str(cfg or ""),
                req_id=str(req_id) if req_id else None,
                slot=req.get("slot") or req.get("alias"),
                alias=req.get("alias"),
                pinned=req.get("pinned"),
                idle_ttl_s=req.get("idle_ttl_s")))
        if cmd == "unload":
            return _tag(DAEMON.unload(slot=req.get("slot") or req.get("alias")))
        if cmd == "cancel":
            target = req.get("id") or req.get("req_id") or req.get("target")
            return _tag(DAEMON.cancel(req_id=str(target) if target else None))
        if cmd == "generate":
            return _tag(DAEMON.generate(str(req.get("prompt", "")),
                                        req.get("config"),
                                        req_id=str(req_id) if req_id else None,
                                        slot=req.get("slot") or req.get("alias")))
        if cmd == "clients":
            return _tag({"clients": _clients_snapshot()})
        if cmd == "kick":
            target = str(req.get("client", ""))
            with _CLIENTS_LOCK:
                c = CLIENTS.get(target)
                kicked = target
                if c is None:
                    for cid, client in CLIENTS.items():
                        if target in {client.get("client_id"),
                                      client.get("name"),
                                      str(client.get("pid"))}:
                            kicked, c = cid, client
                            break
                if c is None:
                    return _tag({"error": f"no client {target!r}"})
                if client_id is not None and kicked == client_id:
                    return _tag({"error": "cannot kick yourself"})
                c["kick"].set()
                sock = c.get("sock")
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
            return _tag({"kicked": kicked})
        if cmd == "stats":
            return _tag(_stats_snapshot())
        if cmd == "config":
            return _tag(DAEMON.config())
        if cmd == "runtime":
            return _tag(DAEMON.runtime_info())
        if cmd == "snapshot":
            return _tag(DAEMON.snapshot())
        if cmd == "count_tokens":
            text = req.get("text") or req.get("prompt") or ""
            if isinstance(req.get("messages"), list):
                # Best effort: concatenate message contents for the count.
                text = "\n".join(str(m.get("content", ""))
                                 for m in req["messages"]
                                 if isinstance(m, dict))
            return _tag(DAEMON.count_tokens(str(text)))
        if cmd == "tokenize":
            text = str(req.get("text") or req.get("prompt") or "")
            with DAEMON._state_lock:
                rt = DAEMON._runtime
            tok = getattr(rt, "tokenize", None) if rt is not None else None
            if not callable(tok):
                return _tag({"error": "runtime does not support tokenize",
                             "code": "unsupported"})
            try:
                return _tag({"tokens": tok(text)})
            except Exception as exc:
                return _tag({"error": str(exc), "code": "internal"})
        if cmd == "embed":
            return _tag(DAEMON.embed(req.get("inputs")))
        if cmd == "models":
            return _tag({"models": _models_snapshot(),
                         "slots": DAEMON.slots_snapshot(),
                         "registry": _registry_list()})
        if cmd == "models.register":
            return _tag(_registry_register(
                req.get("alias"), req.get("config"),
                pinned=bool(req.get("pinned")),
                idle_ttl_s=req.get("idle_ttl_s")))
        if cmd == "models.load":
            alias = str(req.get("alias") or "")
            entry = _registry_get(alias)
            if entry is None:
                return _tag({"error": f"no alias {alias!r}"})
            return _tag(DAEMON.load(
                entry["config"], slot=alias, alias=alias,
                pinned=entry.get("pinned", False),
                idle_ttl_s=entry.get("idle_ttl_s")))
        if cmd == "models.unload":
            name = req.get("alias") or req.get("slot") or "default"
            return _tag(DAEMON.unload(slot=name))
        if cmd == "models.remove":
            return _tag(_registry_remove(str(req.get("alias") or "")))
        if cmd == "metrics":
            return _tag({"metrics": _metrics_text(),
                         "content_type": "text/plain; version=0.0.4"})
        if cmd == "shutdown":
            try:
                DAEMON.unload()
            except Exception:
                pass
            srv = _SERVER
            if srv is not None:
                threading.Timer(0.2, srv.shutdown).start()
            return _tag({"status": "shutdown"})
        return _tag({"error": f"unknown cmd {cmd!r}"})
    except Exception as exc:
        # Do NOT log here — _serve_connection logs once with timing.
        return {"error": str(exc), "code": "internal"}


def _authorized(req: dict, is_tcp: bool) -> bool:
    """Write commands over TCP require the shared token when one exists."""
    if not is_tcp:
        return True
    cmd = req.get("cmd") if isinstance(req, dict) else None
    if cmd not in WRITE_CMDS:
        return True
    token = _auth_token()
    if token is None:
        return True   # no token configured: localhost dev mode
    return str(req.get("token") or "") == token


def _send(handler, obj: dict) -> None:
    handler.wfile.write(
        (json.dumps(obj, ensure_ascii=False) + "\n").encode())
    handler.wfile.flush()


def _serve_connection(handler, is_tcp: bool = False) -> None:
    # Reject immediately if the connection pool is exhausted.
    if not _CONN_SEM.acquire(blocking=False):
        return
    try:
        sock = handler.request
        try:
            sock.settimeout(IDLE_TIMEOUT_S)
        except OSError:
            pass
        # Unix-socket peers must be the same user (0600 socket is the
        # primary control; this is defense in depth).
        if not is_tcp and not _peer_uid_ok(sock):
            try:
                _send(handler, {"error": "peer uid not permitted",
                                "code": "unauthorized"})
            except OSError:
                pass
            return
        cid = _register_client(handler, is_tcp=is_tcp)
        # Per-connection write lock: multiplexed request threads emit
        # interleaved JSON lines; each line stays atomic.
        wlock = threading.Lock()

        def _reply(obj):
            with wlock:
                _send(handler, obj)

        try:
            while True:
                with _CLIENTS_LOCK:
                    kick = CLIENTS.get(cid, {}).get("kick")
                if kick is not None and kick.is_set():
                    break
                try:
                    raw = handler.rfile.readline(MAX_LINE + 1)
                except (socket.timeout, TimeoutError):
                    break
                except OSError:
                    break
                if not raw:
                    break
                if len(raw) > MAX_LINE:
                    try:
                        _reply({"error": "request line too long",
                                "code": "too_large"})
                    except OSError:
                        pass
                    break
                stripped = raw.lstrip()
                if stripped.startswith(HTTP_VERBS):
                    try:
                        _reply({"error": "HTTP is not supported on "
                                         "the runtime protocol port",
                                "code": "bad_request"})
                    except OSError:
                        pass
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    req = json.loads(line)
                except Exception:
                    req = {}
                _client_seen(cid, req if isinstance(req, dict) else {})
                if not _authorized(req if isinstance(req, dict) else {},
                                   is_tcp):
                    resp = {"error": "token required for write commands",
                            "code": "unauthorized"}
                    _log_request("?", resp, 0.0)
                    _reply(resp)
                    continue
                _th = time.time()
                cmd_name = req.get("cmd") if isinstance(req, dict) else None
                if cmd_name in ("generate", "generate_stream"):
                    # Multiplexed: long-running generation runs on its own
                    # thread; this loop keeps reading so the connection can
                    # pipeline more requests. Responses demux by "id".
                    global _INFLIGHT
                    with _INFLIGHT_LOCK:
                        if _INFLIGHT >= MAX_INFLIGHT:
                            busy = True
                        else:
                            _INFLIGHT += 1
                            busy = False
                    if busy:
                        resp = {"error": "too many in-flight requests",
                                "code": "busy"}
                        _log_request(str(cmd_name), resp, 0.0)
                        _reply(resp)
                        continue

                    def _gen_worker(c=cmd_name, l=line, r=req, t=_th):
                        global _INFLIGHT
                        try:
                            if c == "generate_stream":
                                rid = r.get("id") or r.get("req_id")
                                ok = True
                                err = None
                                for ev in DAEMON.generate_stream(
                                        str(r.get("prompt", "")),
                                        r.get("config"),
                                        req_id=str(rid) if rid else None,
                                        slot=r.get("slot") or r.get("alias")):
                                    if isinstance(ev, dict) \
                                            and ev.get("type") == "error":
                                        ok = False
                                        err = ev.get("error")
                                    if rid is not None \
                                            and isinstance(ev, dict):
                                        ev.setdefault("id", rid)
                                    _reply(ev)
                                _log_request("generate_stream",
                                             {"ok": ok, "error": err}
                                             if not ok else {"ok": True},
                                             (time.time() - t) * 1000)
                            else:
                                resp2 = _handle(l, client_id=cid)
                                _log_request(str(c),
                                             resp2 if isinstance(resp2, dict)
                                             else {},
                                             (time.time() - t) * 1000)
                                _reply(resp2 if isinstance(resp2, dict)
                                       else {"error": "bad response"})
                        except Exception as exc:
                            try:
                                _reply({"error": str(exc),
                                        "code": "internal"})
                            except Exception:
                                pass
                        finally:
                            with _INFLIGHT_LOCK:
                                _INFLIGHT -= 1

                    threading.Thread(target=_gen_worker, daemon=True).start()
                    continue
                resp = _handle(line, client_id=cid)
                cmd = req.get("cmd", "?") if isinstance(req, dict) else "?"
                _log_request(str(cmd), resp if isinstance(resp, dict) else {},
                             (time.time() - _th) * 1000)
                _reply(resp if isinstance(resp, dict) else
                       {"error": "bad response"})
        finally:
            _unregister_client(cid)
    finally:
        _CONN_SEM.release()


class _UnixHandler(socketserver.StreamRequestHandler):
    def handle(self):
        _serve_connection(self, is_tcp=False)


class _UnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def server_close(self):
        try:
            super().server_close()
        finally:
            try:
                Path(self.server_address).unlink(missing_ok=True)
            except Exception:
                pass


_SINGLETON_FILE = None


def _acquire_singleton() -> None:
    """flock-based single-instance guard (POSIX only)."""
    global _SINGLETON_FILE
    try:
        import fcntl
    except ImportError:
        return
    lock_path = PROJECT_ROOT / "runtime" / "rama-runtime.lock"
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(lock_path, "a+", encoding="utf-8")
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        _SINGLETON_FILE = fh  # keep referenced for process lifetime
    except OSError:
        raise SystemExit("rama-runtime is already running "
                         f"(lock: {lock_path})")


def _install_signal_handlers() -> None:
    import signal

    def _stop(*_args):
        srv = _SERVER
        if srv is not None:
            threading.Thread(target=srv.shutdown, daemon=True).start()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _stop)
        except (ValueError, OSError):
            pass


def _serve_unix(path: Path) -> None:
    global _SERVER
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    if path.exists():
        # Stale socket from a crashed daemon (singleton lock rules out a
        # live second instance on the same project root).
        try:
            path.unlink()
        except OSError:
            pass
    old_umask = os.umask(0o077)
    try:
        srv = _UnixServer(str(path), _UnixHandler)
    finally:
        os.umask(old_umask)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    atexit.register(lambda: Path(path).unlink(missing_ok=True))
    _SERVER = srv
    print(f"[runtime-daemon] listening on {path}", flush=True)
    try:
        srv.serve_forever()
    finally:
        _SERVER = None
        srv.server_close()


def _serve_tcp(port: int) -> None:
    global _SERVER

    class H(socketserver.StreamRequestHandler):
        def handle(self):
            _serve_connection(self, is_tcp=True)

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    srv.timeout = 1.0
    _SERVER = srv
    tok = _auth_token()
    print(f"[runtime-daemon] listening on 127.0.0.1:{port} "
          f"({'token auth' if tok else 'no token file — write cmds open'})",
          flush=True)
    try:
        srv.serve_forever()
    finally:
        _SERVER = None
        srv.server_close()


def _serve_npipe(name: str) -> None:
    """Windows named-pipe transport (requires pywin32). Each client gets a
    fresh pipe instance; _serve_connection handles the protocol."""
    global _SERVER
    try:
        import win32file
        import win32pipe
        import pywintypes
    except ImportError:
        raise SystemExit("named-pipe transport requires pywin32 "
                         "(pip install pywin32)")
    pipe = name if name.startswith("\\\\.\\pipe\\") else \
        "\\\\.\\pipe\\" + name.lstrip("\\")

    class _RFile:
        def __init__(self, handle):
            self._h = handle
            self._buf = b""

        def readline(self, limit: int = -1):
            while b"\n" not in self._buf:
                try:
                    _err, chunk = win32file.ReadFile(self._h, 65536)
                except pywintypes.error:
                    self._buf += b"\n"
                    break
                if not chunk:
                    self._buf += b"\n"
                    break
                self._buf += chunk
            if b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
            else:
                line, self._buf = self._buf, b""
            return line.decode("utf-8", "replace")

    class _WFile:
        def __init__(self, handle):
            self._h = handle

        def write(self, data: bytes) -> int:
            win32file.WriteFile(self._h, data)
            return len(data)

        def flush(self) -> None:
            pass

    class _Conn:
        client_address = ("npipe", 0)

        def __init__(self, handle):
            self.rfile = _RFile(handle)
            self.wfile = _WFile(handle)
            self._h = handle
            self.request = self   # _register_client expects handler.request
            self._closed = False

        def shutdown(self, _how=None):
            # kick path: closing the handle fails any blocked ReadFile.
            self.close()

        def close(self):
            if not self._closed:
                self._closed = True
                try:
                    win32file.CloseHandle(self._h)
                except Exception:
                    pass

    _stop = threading.Event()

    class _NpipeServer:
        def shutdown(self):
            _stop.set()

    _SERVER = _NpipeServer()
    print(f"[runtime-daemon] listening on {pipe}", flush=True)
    while not _stop.is_set():
        hp = win32pipe.CreateNamedPipe(
            pipe,
            win32pipe.PIPE_ACCESS_DUPLEX,
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE
            | win32pipe.PIPE_WAIT,
            win32pipe.PIPE_UNLIMITED_INSTANCES,
            65536, 65536, 0, None)

        def _accept(handle=hp):
            try:
                win32file.ConnectNamedPipe(handle, None)
            except pywintypes.error as exc:
                # ERROR_NO_DATA / ERROR_PIPE_CONNECTED → client already there
                if getattr(exc, "winerror", None) not in (536, 535):
                    win32file.CloseHandle(handle)
                    return
            conn = _Conn(handle)
            threading.Thread(target=_serve_connection,
                             args=(conn,), kwargs={"is_tcp": True},
                             daemon=True).start()

        # ConnectNamedPipe blocks — run it on a thread so shutdown() can
        # interrupt via _stop + handle close. One accept thread per pipe
        # instance; it exits when a client connects or the handle closes.
        t = threading.Thread(target=_accept, daemon=True)
        t.start()
        while t.is_alive() and not _stop.is_set():
            t.join(timeout=0.5)
        if _stop.is_set():
            try:
                win32file.CloseHandle(hp)
            except Exception:
                pass
            t.join(timeout=2)
            break
    _SERVER = None


# -- client side -------------------------------------------------------------
class _NPipeConn:
    """Socket-like client for a Windows named pipe (win32file). Exposes
    sendall/makefile/readline so call()/stream_call() work unchanged.
    Reads are blocking; the daemon's idle timeout bounds them."""

    def __init__(self, name: str, timeout: float = 30.0):
        try:
            import win32file  # noqa: F401
            import win32pipe  # noqa: F401
        except ImportError as exc:
            raise OSError("named-pipe transport requires pywin32 "
                          "(pip install pywin32)") from exc
        import win32file
        import win32pipe
        pipe = name if name.startswith("\\\\.\\pipe\\") else \
            "\\\\.\\pipe\\" + name.lstrip("\\")
        win32pipe.WaitNamedPipe(pipe, max(1, int(timeout * 1000)))
        self._h = win32file.CreateFile(
            pipe, win32file.GENERIC_READ | win32file.GENERIC_WRITE,
            0, None, win32file.OPEN_EXISTING, 0, None)
        self._buf = b""
        self._closed = False

    def settimeout(self, _t):  # pipes don't support it; reads block
        pass

    def sendall(self, data: bytes) -> None:
        import win32file
        win32file.WriteFile(self._h, data)

    def makefile(self, mode="r", **_kw):
        return self

    def readline(self, limit: int = -1) -> str:
        while b"\n" not in self._buf:
            import win32file
            try:
                _err, chunk = win32file.ReadFile(self._h, 65536)
            except Exception:
                self._buf += b"\n"
                break
            if not chunk:
                self._buf += b"\n"
                break
            self._buf += chunk
        if b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
        else:
            line, self._buf = self._buf, b""
        return line.decode("utf-8", "replace")

    def __iter__(self):
        while True:
            line = self.readline()
            if line == "":
                return
            yield line

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                import win32file
                win32file.CloseHandle(self._h)
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _open_socket(timeout: float, root: Path | None = None,
                 tcp_port: int | None = None):
    kind, val = _endpoint(root, tcp_port)
    if kind == "tcp":
        sock = socket.create_connection(("127.0.0.1", int(val)), timeout=timeout)
        sock.settimeout(timeout)
        return sock
    if kind == "npipe":
        return _NPipeConn(str(val), timeout)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect(str(val))
    return sock


def _with_auth(cmd: dict, tcp_port: int | None) -> dict:
    kind, _ = _endpoint(tcp_port=tcp_port)
    if kind != "tcp":
        return cmd
    if cmd.get("cmd") in WRITE_CMDS and "token" not in cmd:
        tok = _auth_token()
        if tok:
            cmd = dict(cmd)
            cmd["token"] = tok
    return cmd


def stream_call(cmd: dict, *, root: Path | None = None,
               tcp_port: int | None = None, timeout: float = 600):
    """Like call() but for streaming commands: yields each JSON event line
    the daemon writes (token/done/error) until the connection closes."""
    cmd = _with_auth(cmd, tcp_port)
    with _open_socket(timeout, root=root, tcp_port=tcp_port) as sock:
        sock.sendall((json.dumps(cmd, ensure_ascii=False) + "\n").encode())
        f = sock.makefile("r", encoding="utf-8")
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            yield ev
            # The connection stays open for reuse — stop at the terminal
            # event instead of waiting for EOF.
            etype = ev.get("type") or ev.get("ev") if isinstance(ev, dict) else None
            if etype in ("done", "error"):
                return


def socket_path(root: Path | None = None) -> Path:
    env = os.environ.get("RAMA_RUNTIME_ENDPOINT", "").strip()
    if env.startswith("unix:"):
        return Path(env.split(":", 1)[1])
    if env and not env.startswith("tcp:") and not env.isdigit():
        return Path(env)
    return (root or PROJECT_ROOT) / "runtime" / "rama-runtime.sock"


def is_running(root: Path | None = None, tcp_port: int | None = None) -> bool:
    kind, _val = _endpoint(root, tcp_port)
    if kind == "unix":
        p = socket_path(root)
        if not p.exists():
            return False
    try:
        with _open_socket(0.5, root=root, tcp_port=tcp_port):
            return True
    except OSError:
        return False


def call(cmd: dict, *, root: Path | None = None,
         tcp_port: int | None = None, timeout: float = 30.0) -> dict:
    """Send one command to the daemon; returns its JSON response."""
    cmd = _with_auth(cmd, tcp_port)
    with _open_socket(timeout, root=root, tcp_port=tcp_port) as sock:
        sock.sendall((json.dumps(cmd, ensure_ascii=False) + "\n").encode())
        f = sock.makefile("r", encoding="utf-8")
        return json.loads(f.readline())


def _install_windows_task(http_port: int | None = None) -> int:
    """Register a per-user Scheduled Task that starts the daemon at logon."""
    import subprocess
    args = [sys.executable, "-m", "rama_slm.runtime_daemon"]
    if http_port:
        args += ["--http", str(http_port)]
    cmdline = subprocess.list2cmdline(args)
    task = "RamaRuntime"
    r = subprocess.run(
        ["schtasks", "/Create", "/TN", task, "/SC", "ONLOGON",
         "/TR", cmdline, "/F", "/RL", "LIMITED"],
        capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip())
    if r.returncode != 0:
        return r.returncode
    print(f"registered Scheduled Task '{task}' (runs at logon)")
    print(f"start now with:  schtasks /Run /TN {task}")
    return 0


def _install_launchd(http_port: int | None = None) -> int:
    """Write a launchd user agent that keeps rama-runtime alive."""
    if sys.platform == "win32":
        return _install_windows_task(http_port)
    if sys.platform != "darwin":
        print("install-service currently supports macOS launchd only",
              file=sys.stderr)
        return 1
    label = "ai.rama.runtime"
    plist_dir = _P.home() / "Library" / "LaunchAgents"
    plist_dir.mkdir(parents=True, exist_ok=True)
    plist = plist_dir / f"{label}.plist"
    log_dir = _P.home() / ".rama" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    import plistlib
    args = [sys.executable, "-m", "rama_slm.runtime_daemon"]
    if http_port:
        args += ["--http", str(http_port)]
    payload = {
        "Label": label,
        "ProgramArguments": args,
        "WorkingDirectory": str(PROJECT_ROOT),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "StandardOutPath": str(log_dir / "runtime_daemon.launchd.log"),
        "StandardErrorPath": str(log_dir / "runtime_daemon.launchd.log"),
        "ProcessType": "Background",
    }
    plist.write_bytes(plistlib.dumps(payload))
    print(f"wrote {plist}")
    print("load it with:  launchctl bootstrap gui/$UID "
          f"{plist}   (or: launchctl load {plist})")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "install-service":
        port = None
        if "--http" in argv:
            i = argv.index("--http")
            if i + 1 < len(argv):
                port = int(argv[i + 1])
        return _install_launchd(port)
    ap = argparse.ArgumentParser(prog="rama-runtime")
    ap.add_argument("--socket", default=str(DEFAULT_SOCK))
    ap.add_argument("--tcp", type=int, default=None, help="TCP port instead of unix socket")
    ap.add_argument("--http", type=int, default=None,
                    help="also serve the OpenAI-compatible HTTP API on this port")
    ap.add_argument("--npipe", default=None,
                    help="serve on a Windows named pipe (e.g. rama-runtime)")
    args = ap.parse_args(argv)
    _acquire_singleton()
    _install_signal_handlers()
    _start_janitor()
    http_srv = None
    if args.http:
        from . import runtime_http
        http_srv = runtime_http.serve_http(args.http)
        threading.Thread(target=http_srv.serve_forever, daemon=True).start()
        print(f"[runtime-daemon] OpenAI HTTP API on 127.0.0.1:{args.http}",
              flush=True)
    try:
        if args.npipe:
            _serve_npipe(args.npipe)
        elif args.tcp:
            _serve_tcp(args.tcp)
        elif sys.platform == "win32":
            _serve_tcp(DEFAULT_TCP_PORT)
        else:
            _serve_unix(Path(args.socket))
    finally:
        if http_srv is not None:
            http_srv.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
