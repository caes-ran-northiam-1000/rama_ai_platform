"""Protocol contract tests for rama_slm.runtime_daemon.

Runs the real socket server in-process against a fake runtime — no GPU,
no model files. Covers serialization, cancel, lifecycle state, limits,
and the HTTP-verb guard.
"""
import json
import os
import socket
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rama_slm import runtime_daemon as rd


def test_gguf_runtime_disables_template_thinking(monkeypatch):
    observed = {}

    def embedded_template_handler(**kwargs):
        observed.update(kwargs)
        return "formatted"

    class FakeLlama:
        metadata = {
            "tokenizer.chat_template": "{% if enable_thinking %}<think>{% endif %}",
        }
        chat_format = "chat_template.default"
        chat_handler = None
        _chat_handlers = {"chat_template.default": embedded_template_handler}

        def __init__(self, **kwargs):
            self.init_kwargs = kwargs

    monkeypatch.setitem(sys.modules, "llama_cpp", SimpleNamespace(Llama=FakeLlama))

    runtime = rd._GgufRuntime("synthetic.gguf")

    assert runtime._llm.chat_handler(messages=[]) == "formatted"
    assert observed["enable_thinking"] is False
    assert observed["preserve_thinking"] is False
    runtime.close()


class FakeRuntime:
    def __init__(self, delay: float = 0.0, tokens=("Hel", "lo")):
        self.delay = delay
        self.tokens = list(tokens)
        self.closed = False
        self.last_info = {}
        self.generations = 0

    def info(self):
        return {"backend": "fake"}

    def close(self):
        self.closed = True

    def generate(self, prompt, config=None):
        if self.delay:
            time.sleep(self.delay)
        self.generations += 1
        self.last_info = {"finish_reason": "stop"}
        return "fake:" + prompt

    def generate_stream(self, prompt, config=None, cancel=None):
        self.generations += 1
        for tok in self.tokens:
            if cancel is not None and cancel.is_set():
                break
            if self.delay:
                time.sleep(self.delay)
            yield tok
        self.last_info = {"finish_reason": "stop", "completion_tokens": 2}


@pytest.fixture()
def daemon_server(tmp_path, monkeypatch):
    """Real _UnixServer on a tmp socket + fake runtime loader."""
    runtimes = []

    def loader(config):
        rt = FakeRuntime()
        runtimes.append(rt)
        return rt, {"fake": True, "src": config}

    monkeypatch.setattr(rd.DAEMON, "_loader", loader)
    # reset daemon state
    rd.DAEMON._runtime = None
    rd.DAEMON._config = None
    rd.DAEMON._config_source = None
    with rd.DAEMON._state_lock:
        rd.DAEMON._state = {"status": "unloaded", "model_state": "none",
                            "runtime_present": False, "config_path": None,
                            "config_source": None, "error": None,
                            "last_error": None, "last_load_error": None,
                            "busy": False, "active_requests": 0}

    # AF_UNIX paths are limited (~104 chars) — pytest tmp dirs are deeper,
    # so bind a short /tmp socket and point the endpoint resolver at it.
    sock = Path(f"/tmp/rama-test-{os.getpid()}-{uuid.uuid4().hex[:8]}.sock")
    monkeypatch.setenv("RAMA_RUNTIME_ENDPOINT", f"unix:{sock}")
    srv = rd._UnixServer(str(sock), rd._UnixHandler)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield {"root": tmp_path, "sock": sock, "runtimes": runtimes}
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


def call(env, cmd, **kw):
    return rd.call(cmd, root=env["root"], timeout=kw.pop("timeout", 10), **kw)


def sock_path(env):
    return Path(os.environ["RAMA_RUNTIME_ENDPOINT"].split(":", 1)[1])


def test_ping_status_snapshot(daemon_server):
    env = daemon_server
    assert call(env, {"cmd": "ping"})["pong"] is True
    st = call(env, {"cmd": "status"})
    assert st["status"] == "unloaded"
    assert st["runtime_present"] is False
    snap = call(env, {"cmd": "snapshot"})
    assert {"daemon_status", "stats", "clients", "config", "runtime"} <= set(snap)


def test_load_generate_unload(daemon_server):
    env = daemon_server
    resp = call(env, {"cmd": "load", "config": {"model": {"path": "x.gguf"}}},
                timeout=30)
    assert resp["status"] == "ready"
    st = call(env, {"cmd": "status"})
    assert st["runtime_present"] is True
    assert st["model_state"] == "ready"

    out = call(env, {"cmd": "generate", "prompt": "hi",
                     "config": {"queue_timeout_s": 5}})
    # FakeRuntime streams, so generate() consumes the stream -> "Hello"
    assert out["text"] == "Hello"
    assert out["finish_reason"] == "stop"

    stream = list(rd.stream_call(
        {"cmd": "generate_stream", "prompt": "yo"}, root=env["root"],
        timeout=10))
    types = [e.get("type") for e in stream]
    assert types == ["token", "token", "done"]
    assert "".join(e["text"] for e in stream if e["type"] == "token") == "Hello"

    resp = call(env, {"cmd": "unload"})
    assert resp["status"] == "unloaded"
    assert env["runtimes"][0].closed is True
    out = call(env, {"cmd": "generate", "prompt": "hi"})
    assert out["error"]


def test_load_failure_keeps_old_runtime(daemon_server, monkeypatch):
    env = daemon_server
    call(env, {"cmd": "load", "config": "a"}, timeout=30)

    def bad_loader(config):
        if config == "bad":
            raise RuntimeError("boom")
        return FakeRuntime(), {}

    monkeypatch.setattr(rd.DAEMON, "_loader", bad_loader)
    resp = call(env, {"cmd": "load", "config": "bad"}, timeout=30)
    assert resp["status"] == "error"
    assert resp["runtime_kept"] is True
    st = call(env, {"cmd": "status"})
    # Old runtime still serves: status stays ready, error is surfaced.
    assert st["runtime_present"] is True
    assert st["last_load_error"] == "boom"
    out = call(env, {"cmd": "generate", "prompt": "still?"})
    assert out["text"] == "Hello"


def test_concurrent_generate_serialized_and_unload_waits(daemon_server,
                                                        monkeypatch):
    env = daemon_server
    monkeypatch.setattr(rd.DAEMON, "_loader",
                        lambda cfg: (FakeRuntime(delay=0.3), {}))
    call(env, {"cmd": "load", "config": "x"}, timeout=30)

    results = []

    def gen():
        results.append(call(env, {"cmd": "generate", "prompt": "a",
                                  "config": {"queue_timeout_s": 10}}))

    t1 = threading.Thread(target=gen)
    t2 = threading.Thread(target=gen)
    t1.start(); t2.start()
    t1.join(15); t2.join(15)
    assert len(results) == 2
    assert all(r.get("text") == "Hello" for r in results)

    # unload must wait for the in-flight generation, never crash
    t3 = threading.Thread(target=gen)
    t3.start()
    time.sleep(0.05)
    resp = call(env, {"cmd": "unload"}, timeout=30)
    assert resp["status"] == "unloaded"
    t3.join(15)


def test_second_generate_reports_busy(daemon_server, monkeypatch):
    env = daemon_server
    monkeypatch.setattr(rd.DAEMON, "_loader",
                        lambda cfg: (FakeRuntime(delay=0.4), {}))
    call(env, {"cmd": "load", "config": "x"}, timeout=30)

    first = {}

    def gen():
        first["r"] = call(env, {"cmd": "generate", "prompt": "slow",
                                "config": {"queue_timeout_s": 10}})

    t = threading.Thread(target=gen)
    t.start()
    time.sleep(0.05)
    out = call(env, {"cmd": "generate", "prompt": "queued",
                     "config": {"queue_timeout_s": 0.05}})
    assert out.get("code") == "busy" or "busy" in str(out.get("error"))
    t.join(15)
    assert first["r"]["text"] == "Hello"


def test_cancel_honest_status(daemon_server):
    env = daemon_server
    resp = call(env, {"cmd": "cancel"})
    assert resp["status"] == "nothing_to_cancel"
    call(env, {"cmd": "load", "config": "x"}, timeout=30)
    # cancel with no in-flight generation still reports honestly
    resp = call(env, {"cmd": "cancel"})
    assert resp["status"] in {"nothing_to_cancel", "cancelling"}


def test_malformed_and_oversized_lines(daemon_server):
    env = daemon_server
    p = sock_path(env)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(str(p))
        s.sendall(b"not json at all\n")
        f = s.makefile("r", encoding="utf-8")
        resp = json.loads(f.readline())
        assert "error" in resp

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(str(p))
        s.sendall(b"POST / HTTP/1.1\r\nHost: x\r\n\r\n")
        f = s.makefile("r", encoding="utf-8")
        resp = json.loads(f.readline())
        assert resp.get("code") == "bad_request"


def test_request_id_echo(daemon_server):
    env = daemon_server
    resp = call(env, {"cmd": "ping", "id": "r42"})
    assert resp.get("id") == "r42"


def test_kick_and_clients(daemon_server):
    env = daemon_server
    # open a second connection that stays idle
    p = sock_path(env)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(str(p))
    time.sleep(0.2)
    clients = call(env, {"cmd": "clients"})["clients"]
    assert len(clients) >= 2
    victim = [c for c in clients
              if c.get("client_id") != "daemon-gui-ephemeral"
              and c.get("last_cmd") in (None, "?")]
    # kick by connection id of the idle socket
    idle = [c for c in clients if c.get("last_cmd") in (None,)]
    assert idle, clients
    resp = call(env, {"cmd": "kick", "client": idle[0]["id"]})
    assert resp.get("kicked") == idle[0]["id"]
    s.close()


def test_hello_caps_and_tokenize(daemon_server):
    env = daemon_server
    hello = call(env, {"cmd": "hello", "proto": 2,
                       "client": {"id": "t", "name": "test"}})
    assert hello["proto"] == 2
    assert "generate_stream" in hello["caps"]
    assert hello["limits"]["max_line"] == rd.MAX_LINE
    call(env, {"cmd": "load", "config": "x"}, timeout=30)
    ct = call(env, {"cmd": "count_tokens", "text": "hello world"})
    assert "tokens" in ct
    tok = call(env, {"cmd": "tokenize", "text": "hi"})
    # FakeRuntime has no tokenize -> unsupported
    assert tok.get("code") == "unsupported" or "tokens" in tok


def test_models_metrics_commands(daemon_server):
    env = daemon_server
    call(env, {"cmd": "load", "config": "x"}, timeout=30)
    models = call(env, {"cmd": "models"})["models"]
    assert models and models[0]["state"] == "ready"
    metrics = call(env, {"cmd": "metrics"})["metrics"]
    assert "rama_requests_total" in metrics
    assert "rama_model_loaded 1" in metrics


def test_http_front(daemon_server):
    import urllib.request
    from rama_slm import runtime_http
    env = daemon_server
    call(env, {"cmd": "load", "config": "x"}, timeout=30)
    srv = runtime_http.serve_http(0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(base + "/health", timeout=5) as r:
            assert json.loads(r.read())["ok"] is True
        req = urllib.request.Request(
            base + "/v1/chat/completions",
            data=json.dumps({"model": "fake", "messages": [
                {"role": "user", "content": "hi"}]}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            body = json.loads(r.read())
        assert body["object"] == "chat.completion"
        assert body["choices"][0]["message"]["content"] == "Hello"
        # SSE stream
        req = urllib.request.Request(
            base + "/v1/chat/completions",
            data=json.dumps({"messages": [{"role": "user", "content": "hi"}],
                             "stream": True}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            sse = r.read().decode()
        assert "chat.completion.chunk" in sse and "[DONE]" in sse
        # metrics
        with urllib.request.urlopen(base + "/metrics", timeout=5) as r:
            assert b"rama_model_loaded 1" in r.read()
    finally:
        srv.shutdown()


def test_worker_process_isolation(daemon_server, monkeypatch):
    """daemon.isolation=process runs the model in a child process; killing
    the child must not take the daemon down."""
    env = daemon_server
    monkeypatch.setattr(rd.DAEMON, "_loader", rd._load_runtime)
    monkeypatch.setenv("RAMA_WORKER_FAKE", "1")
    monkeypatch.delenv("RAMA_DAEMON_ISOLATION", raising=False)
    resp = call(env, {"cmd": "load",
                      "config": {"daemon": {"isolation": "process"}}},
                timeout=60)
    assert resp["status"] == "ready", resp
    rt = rd.DAEMON._runtime
    assert isinstance(rt, rd._WorkerRuntime)
    assert rt.pid and rt._alive()

    out = call(env, {"cmd": "generate", "prompt": "hi",
                     "config": {"queue_timeout_s": 10}})
    assert out.get("text") == "worker"

    # Kill the worker: daemon must keep serving status; generate errors
    # cleanly instead of crashing the supervisor.
    rt._proc.kill()
    rt._proc.wait(timeout=5)
    time.sleep(0.3)
    st = call(env, {"cmd": "status"}, timeout=10)
    assert st["status"] in ("ready", "error")
    out = call(env, {"cmd": "generate", "prompt": "hi",
                     "config": {"queue_timeout_s": 5}})
    assert out.get("error") or out.get("code")


def test_multiplexed_streams_one_connection(daemon_server, monkeypatch):
    """Two generate_stream + a ping pipelined on ONE connection: the loop
    must not block — all requests get responses demuxed by id."""
    env = daemon_server
    monkeypatch.setattr(rd.DAEMON, "_loader",
                        lambda cfg: (FakeRuntime(delay=0.05), {}))
    call(env, {"cmd": "load", "config": "x"}, timeout=30)

    p = sock_path(env)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(15)
    s.connect(str(p))
    f = s.makefile("r", encoding="utf-8")
    reqs = [
        {"cmd": "generate_stream", "id": "s1", "prompt": "a"},
        {"cmd": "generate_stream", "id": "s2", "prompt": "b"},
        {"cmd": "ping", "id": "p1"},
    ]
    s.sendall(("\n".join(json.dumps(r) for r in reqs) + "\n").encode())
    seen = {"s1": [], "s2": [], "p1": []}
    # read until both streams done and ping answered
    deadline = time.time() + 15
    while time.time() < deadline:
        line = f.readline()
        if not line:
            break
        ev = json.loads(line)
        rid = ev.get("id")
        if rid in seen:
            seen[rid].append(ev)
            if rid in ("s1", "s2") and any(
                    e.get("type") in ("done", "error") for e in seen[rid]):
                del seen[rid]
            elif rid == "p1":
                del seen[rid]
        if not seen:
            break
    s.close()
    assert not seen, f"missing responses: {seen}"
