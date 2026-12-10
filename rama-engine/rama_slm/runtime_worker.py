"""rama-runtime worker — model runtime isolated in a child process.

Spawned by the supervisor daemon when isolation="process". Speaks the same
JSON-lines protocol over stdin/stdout as the socket daemon, so a llama.cpp
crash or OOM kills only this process — the supervisor keeps serving status.

Protocol (one JSON object per line on stdin, responses/events on stdout):
  {"cmd":"load","config":{...}}          -> {"status":"ready"|"error",...}
  {"cmd":"generate","prompt":...,"config":{...}} -> {"text","info"} | {"error"}
  {"cmd":"generate_stream",...}          -> token/done/error event lines
  {"cmd":"cancel","id"?:...}             -> {"status":"cancelling"|...}
  {"cmd":"count_tokens","text"|"prompt"|"messages"} -> {"tokens","exact"}
  {"cmd":"embed","inputs":[...]}         -> {"embeddings":[...]} | {"error"}
  {"cmd":"status"|"unload"|"shutdown"|"ping"}

RAMA_WORKER_FAKE=1 loads a built-in stub runtime (used by tests).
"""
from __future__ import annotations

import json
import os
import sys


def _strip_isolation(config):
    """Remove daemon.isolation so the worker's own load stays in-process."""
    if isinstance(config, dict):
        cfg = dict(config)
        daemon = dict(cfg.get("daemon") or {})
        daemon.pop("isolation", None)
        if daemon:
            cfg["daemon"] = daemon
        elif "daemon" in cfg:
            cfg.pop("daemon")
        return cfg
    return config


class _FakeRuntime:
    """Test stub — same surface the daemon expects."""

    def __init__(self, config):
        self.config = config
        self.closed = False
        self.last_info = {}

    def info(self):
        return {"backend": "fake-worker"}

    def close(self):
        self.closed = True

    def generate(self, prompt, config=None):
        self.last_info = {"finish_reason": "stop"}
        return "worker:" + prompt

    def generate_stream(self, prompt, config=None, cancel=None):
        for tok in ("work", "er"):
            if cancel is not None and cancel.is_set():
                break
            yield tok
        self.last_info = {"finish_reason": "stop", "completion_tokens": 2}

    def tokenize(self, text):
        return [ord(c) for c in str(text)][:512]


def _make_daemon():
    from rama_slm import runtime_daemon as rd

    if os.environ.get("RAMA_WORKER_FAKE"):
        rd.DAEMON._loader = lambda cfg: (_FakeRuntime(cfg), {"fake": True})
    else:
        real_load = rd._load_runtime
        rd.DAEMON._loader = lambda cfg: real_load(_strip_isolation(cfg))
    return rd.DAEMON


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    daemon = _make_daemon()
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            _send({"error": "invalid JSON"})
            continue
        if not isinstance(req, dict):
            _send({"error": "request must be a JSON object"})
            continue
        cmd = req.get("cmd")
        req_id = req.get("id") or req.get("req_id")

        def tag(resp):
            if req_id is not None and isinstance(resp, dict):
                resp["id"] = req_id
            return resp

        try:
            if cmd == "ping":
                _send(tag({"pong": True, "ts": __import__("time").time()}))
            elif cmd == "status":
                _send(tag(daemon.status()))
            elif cmd == "load":
                cfg = req.get("config")
                _send(tag(daemon.load(cfg if isinstance(cfg, dict)
                                     else str(cfg or ""))))
            elif cmd == "unload":
                _send(tag(daemon.unload()))
            elif cmd == "generate":
                _send(tag(daemon.generate(
                    str(req.get("prompt", "")), req.get("config"),
                    req_id=str(req_id) if req_id else None)))
            elif cmd == "generate_stream":
                rid = str(req_id) if req_id else None
                for ev in daemon.generate_stream(
                        str(req.get("prompt", "")), req.get("config"),
                        req_id=rid):
                    if rid is not None and isinstance(ev, dict):
                        ev.setdefault("id", rid)
                    _send(ev)
            elif cmd == "cancel":
                target = req.get("id") or req.get("req_id") or req.get("target")
                _send(tag(daemon.cancel(req_id=str(target) if target else None)))
            elif cmd == "count_tokens":
                text = req.get("text") or req.get("prompt") or ""
                _send(tag(daemon.count_tokens(str(text))))
            elif cmd == "embed":
                _send(tag(daemon.embed(req.get("inputs"))))
            elif cmd == "shutdown":
                try:
                    daemon.unload()
                except Exception:
                    pass
                _send(tag({"status": "shutdown"}))
                return 0
            else:
                _send(tag({"error": f"unknown cmd {cmd!r}"}))
        except Exception as exc:
            _send(tag({"error": str(exc)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
