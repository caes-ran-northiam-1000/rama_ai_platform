"""OpenAI-compatible HTTP front for rama-runtime.

Serves /v1/chat/completions (JSON + SSE), /v1/completions, /v1/models,
/health and /metrics on 127.0.0.1. Bearer-token auth when a token is
configured (~/.rama/runtime_token or RAMA_RUNTIME_TOKEN); binds localhost
only and enforces a body size limit.

Started by the daemon with ``python -m rama_slm.runtime_daemon --http PORT``.
"""
from __future__ import annotations

import json
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import runtime_daemon as rd

MAX_BODY = 4 * 1024 * 1024
API_VERSION = "v1"


def _model_id() -> str:
    try:
        st = rd.DAEMON.status()
        return st.get("config_path") or st.get("config_source") or "rama-runtime"
    except Exception:
        return "rama-runtime"


def _usage_from_info(info: dict, prompt_text: str = "") -> dict:
    usage = (info or {}).get("usage") or {}
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    if prompt_tokens is None and prompt_text:
        try:
            ct = rd.DAEMON.count_tokens(prompt_text)
            prompt_tokens = ct.get("tokens")
        except Exception:
            prompt_tokens = None
    if completion_tokens is None:
        completion_tokens = (info or {}).get("completion_tokens")
    total = None
    if prompt_tokens is not None and completion_tokens is not None:
        total = prompt_tokens + completion_tokens
    out = {}
    if prompt_tokens is not None:
        out["prompt_tokens"] = prompt_tokens
    if completion_tokens is not None:
        out["completion_tokens"] = completion_tokens
    if total is not None:
        out["total_tokens"] = total
    return out


class _Handler(BaseHTTPRequestHandler):
    server_version = "RamaRuntime/2"
    protocol_version = "HTTP/1.1"

    # -- helpers ---------------------------------------------------------
    def log_message(self, fmt, *args):  # quiet; daemon log covers requests
        pass

    def _send_json(self, code: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, code: int, message: str, err_type: str = "invalid_request_error"):
        self._send_json(code, {"error": {"message": message, "type": err_type,
                                         "code": code}})

    def _authorized(self) -> bool:
        token = rd._auth_token()
        if token is None:
            return True  # localhost dev mode; socket auth still applies
        auth = self.headers.get("Authorization", "")
        return auth == f"Bearer {token}"

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            return None, "missing or oversized body"
        try:
            return json.loads(self.rfile.read(length)), None
        except ValueError as exc:
            return None, f"invalid JSON: {exc}"

    # -- routes ----------------------------------------------------------
    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path == "/health" or path == "/healthz":
            st = rd.DAEMON.status()
            self._send_json(200, {"ok": True, "status": st.get("status"),
                                  "runtime_present": st.get("runtime_present"),
                                  "busy": st.get("busy"),
                                  "uptime_s": rd._stats_snapshot().get("uptime_s")})
            return
        if path == "/metrics":
            body = rd._metrics_text().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == f"/{API_VERSION}/models":
            models = [{"id": m.get("id") or m.get("alias") or "default",
                       "object": "model", "created": int(rd._STATS["started"]),
                       "owned_by": "rama"}
                      for m in rd._models_snapshot()]
            if not models:
                models = [{"id": _model_id(), "object": "model",
                           "created": int(rd._STATS["started"]),
                           "owned_by": "rama", "status": "unloaded"}]
            self._send_json(200, {"object": "list", "data": models})
            return
        self._send_error(404, f"unknown path {path}")

    def do_POST(self):
        if not self._authorized():
            self._send_error(401, "invalid or missing bearer token",
                             "authentication_error")
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        payload, err = self._read_json()
        if err:
            self._send_error(400, err)
            return
        if not isinstance(payload, dict):
            self._send_error(400, "request body must be a JSON object")
            return
        if path == f"/{API_VERSION}/chat/completions":
            self._chat_completions(payload)
        elif path == f"/{API_VERSION}/completions":
            self._completions(payload)
        elif path == f"/{API_VERSION}/embeddings":
            self._embeddings(payload)
        else:
            self._send_error(404, f"unknown path {path}")

    # -- OpenAI endpoints -------------------------------------------------
    def _chat_completions(self, payload: dict) -> None:
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            self._send_error(400, "'messages' must be a non-empty list")
            return
        stream = bool(payload.get("stream"))
        cfg = {k: payload[k] for k in
               ("temperature", "top_p", "top_k", "max_tokens", "seed", "stop")
               if k in payload}
        if "max_new_tokens" not in cfg and payload.get("max_tokens"):
            cfg["max_new_tokens"] = payload["max_tokens"]
        cfg["messages"] = messages
        model = str(payload.get("model") or _model_id())
        req_id = "http-" + uuid.uuid4().hex[:10]

        if stream:
            self._sse_chat(model, req_id, messages, cfg)
            return

        prompt_text = "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')}"
                                for m in messages if isinstance(m, dict))
        # Pass both: runtimes with chat-template support use "messages";
        # others fall back to the rendered prompt.
        cfg["messages"] = messages
        resp = rd.DAEMON.generate(prompt_text, cfg, req_id=req_id)
        text = resp.get("text", "")
        info = resp.get("info") or {}
        finish = resp.get("finish_reason") or info.get("finish_reason") or "stop"
        if resp.get("error") and not text:
            code = 503 if resp.get("code") == "no_model" else 500
            self._send_error(code, str(resp["error"]))
            return
        self._send_json(200, {
            "id": f"chatcmpl-{req_id}", "object": "chat.completion",
            "created": int(time.time()), "model": model,
            "choices": [{"index": 0,
                         "message": {"role": "assistant", "content": text},
                         "finish_reason": finish}],
            "usage": _usage_from_info(info, prompt_text)})

    def _sse_chat(self, model: str, req_id: str, messages: list,
                  cfg: dict) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        created = int(time.time())
        cid = f"chatcmpl-{req_id}"

        def chunk(delta: dict, finish=None, usage=None):
            obj = {"id": cid, "object": "chat.completion.chunk",
                   "created": created, "model": model,
                   "choices": [{"index": 0, "delta": delta,
                                "finish_reason": finish}]}
            if usage:
                obj["usage"] = usage
            return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

        try:
            self.wfile.write(chunk({"role": "assistant"}).encode())
            self.wfile.flush()
            finish = "stop"
            info = {}
            err = None
            for ev in rd.DAEMON.generate_stream(
                    "", {**cfg, "messages": messages}, req_id=req_id):
                etype = ev.get("type")
                if etype == "token":
                    self.wfile.write(
                        chunk({"content": ev.get("text", "")}).encode())
                    self.wfile.flush()
                elif etype == "done":
                    finish = ev.get("finish_reason") or "stop"
                    info = ev.get("info") or {}
                elif etype == "error":
                    err = ev.get("error")
                    finish = "error"
                    break
            if err:
                self.wfile.write(
                    f"data: {json.dumps({'error': {'message': err}})}\n\n"
                    .encode())
            else:
                prompt_text = "\n".join(
                    str(m.get("content", "")) for m in messages
                    if isinstance(m, dict))
                usage = _usage_from_info(info, prompt_text)
                self.wfile.write(chunk({}, finish=finish,
                                      usage=usage or None).encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _completions(self, payload: dict) -> None:
        prompt = payload.get("prompt")
        if not isinstance(prompt, str) or not prompt:
            self._send_error(400, "'prompt' must be a non-empty string")
            return
        cfg = {k: payload[k] for k in
               ("temperature", "top_p", "top_k", "max_tokens", "seed", "stop")
               if k in payload}
        if "max_new_tokens" not in cfg and payload.get("max_tokens"):
            cfg["max_new_tokens"] = payload["max_tokens"]
        resp = rd.DAEMON.generate(prompt, cfg,
                                  req_id="http-" + uuid.uuid4().hex[:10])
        if resp.get("error") and not resp.get("text"):
            code = 503 if resp.get("code") == "no_model" else 500
            self._send_error(code, str(resp["error"]))
            return
        info = resp.get("info") or {}
        self._send_json(200, {
            "id": f"cmpl-{uuid.uuid4().hex[:12]}",
            "object": "text_completion",
            "created": int(time.time()),
            "model": str(payload.get("model") or _model_id()),
            "choices": [{"index": 0, "text": resp.get("text", ""),
                         "finish_reason": resp.get("finish_reason")
                         or info.get("finish_reason") or "stop"}],
            "usage": _usage_from_info(info, prompt)})

    def _embeddings(self, payload: dict) -> None:
        inputs = payload.get("input")
        if inputs is None:
            self._send_error(400, "'input' is required")
            return
        if isinstance(inputs, str):
            inputs = [inputs]
        resp = rd.DAEMON.embed(inputs)
        if resp.get("error"):
            code = 503 if resp.get("code") == "no_model" else (
                501 if resp.get("code") == "unsupported" else 500)
            self._send_error(code, str(resp["error"]))
            return
        embeddings = resp.get("embeddings")
        data = []
        if isinstance(embeddings, list):
            for i, emb in enumerate(embeddings):
                vec = emb if isinstance(emb, list) else list(emb)
                data.append({"object": "embedding", "index": i,
                             "embedding": vec})
        self._send_json(200, {
            "object": "list",
            "data": data,
            "model": str(payload.get("model") or _model_id()),
            "usage": {"prompt_tokens": 0, "total_tokens": 0}})


def serve_http(port: int, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """Start the OpenAI-compatible front; returns the server (call
    serve_forever on it or run in a thread)."""
    srv = ThreadingHTTPServer((host, int(port)), _Handler)
    srv.daemon_threads = True
    return srv
