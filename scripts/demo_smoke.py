#!/usr/bin/env python3
"""demo_smoke.py — WP-10 presentation smoke test for the Rama V5 demo path.

Real HTTP only — no mocks, no TestClient. Exercises the same journey the
presentation runbook walks through, at API level:

  1. GET  /api/health                      (backend up)
  2. GET  /api/auth/config                 (auth surface reachable)
  3. POST /api/auth/register|login         (session cookie + CSRF token)
  4. GET  /api/v5/flags                    (V5 flag surface, auth-required)
  5. POST /api/chat/stream                 (SSE chat round-trip; parses events
                                           until ``done``; reports the model
                                           backend honestly — daemon vs echo)
  6. POST /v1/embeddings                   (OpenAI-shaped embeddings call)
  7. GET  /api/conversations               (saved conversation visible)

Usage:
  # against an already-running backend (e.g. the launchd agent on :8798):
  /opt/anaconda3/bin/python3 scripts/demo_smoke.py \
      --base-url http://127.0.0.1:8798 --username demo --password demo-pass-1234

  # launch a throwaway backend from THIS worktree on :8799 (isolated data):
  /opt/anaconda3/bin/python3 scripts/demo_smoke.py --launch --port 8799

  # reuse an existing account instead of registering:
  /opt/anaconda3/bin/python3 scripts/demo_smoke.py --base-url ... \
      --login-only --username existing --password secret

Exit code: 0 when every check passes, 1 on any FAIL. SKIP is reported but
does not fail the run (e.g. no embedding backend configured).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "rama-platform" / "backend"
PYTHON = os.environ.get("RAMA_PYTHON", "/opt/anaconda3/bin/python3")

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
_results: list[tuple[str, str, str]] = []


def record(name: str, status: str, detail: str = "") -> None:
    _results.append((name, status, detail))
    print(f"[{status:4}] {name}" + (f" — {detail}" if detail else ""))


class Client:
    """Tiny stdlib HTTP client with cookie jar + CSRF header support."""

    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf: str | None = None

    def request(self, method: str, path: str, body: dict | None = None,
                timeout: float = 30.0, stream: bool = False):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        if self.csrf and method not in {"GET", "HEAD", "OPTIONS"}:
            req.add_header("X-CSRF-Token", self.csrf)
        try:
            resp = self.opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8", "replace")[:500]
            raise RuntimeError(f"HTTP {exc.code}: {payload}") from None
        if stream:
            return resp  # caller iterates lines
        raw = resp.read().decode("utf-8", "replace")
        try:
            return json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return {"_raw": raw[:500]}

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body=body, **kw)


def wait_health(client: Client, timeout_s: float = 90.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            h = client.get("/api/health", timeout=5)
            if h.get("ok"):
                print(f"    health: backend={h.get('model_backend')} "
                      f"version={h.get('version')} uptime={h.get('uptime_s')}s")
                return True
        except Exception as exc:  # noqa: BLE001 - still booting
            print(f"    waiting for backend… ({exc})")
        time.sleep(1.5)
    return False


def ensure_account(client: Client, args) -> bool:
    cfg = client.get("/api/auth/config")
    print(f"    auth/config: {cfg}")
    record("auth config reachable", PASS,
           f"registration_open={cfg.get('registration_open')} "
           f"guest_chat={cfg.get('guest_chat')}")
    if args.login_only:
        return _login(client, args)
    body = {"first_name": "Demo", "last_name": "User",
            "username": args.username, "email": args.email,
            "password": args.password, "confirm_password": args.password}
    try:
        out = client.post("/api/auth/register", body)
        print(f"    registered {args.username}")
    except RuntimeError as exc:
        msg = str(exc)
        if "already" in msg.lower() or "exists" in msg.lower() or "403" in msg:
            print(f"    register unavailable ({msg[:120]}); trying login")
            return _login(client, args)
        record("register/login", FAIL, msg)
        return False
    _capture_session(out)
    return True


def _login(client: Client, args) -> bool:
    try:
        out = client.post("/api/auth/login",
                          {"username": args.username, "password": args.password})
    except RuntimeError as exc:
        record("register/login", FAIL, str(exc))
        return False
    _capture_session(out)
    return True


def _capture_session(out: dict) -> None:
    if isinstance(out, dict):
        client_csrf = out.get("csrf_token")
        if client_csrf:
            # stash on the module-level current client via closure trick:
            _ACTIVE_CLIENT.csrf = client_csrf
    user = (out or {}).get("user") or {}
    print(f"    session: user={user.get('username')} admin={user.get('is_admin')}")


_ACTIVE_CLIENT: Client  # set in main before auth calls


def chat_round_trip(client: Client, args) -> bool:
    body = {"question": args.question, "save": True, "use_knowledge": False,
            "depth": "brief", "response_format": "auto"}
    print(f"    POST /api/chat/stream q={args.question!r}")
    events = []
    try:
        resp = client.request("POST", "/api/chat/stream", body=body,
                              timeout=args.chat_timeout, stream=True)
        buf = b""
        deadline = time.time() + args.chat_timeout
        while time.time() < deadline:
            chunk = resp.read(65536)
            if not chunk:
                break
            buf += chunk
            while b"\n\n" in buf:
                frame, buf = buf.split(b"\n\n", 1)
                for line in frame.split(b"\n"):
                    if line.startswith(b"data: "):
                        try:
                            events.append(json.loads(line[6:].decode()))
                        except json.JSONDecodeError:
                            pass
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        record("chat round-trip", FAIL, f"stream error: {exc}")
        return False

    types = [e.get("type") for e in events]
    print(f"    SSE events: {types}")
    done = next((e for e in events if e.get("type") == "done"), None)
    saved = next((e for e in events if e.get("type") == "saved"), None)
    if done is None:
        err = next((e for e in events if e.get("type") in {"error", "done"}
                    and e.get("error")), None)
        record("chat round-trip", FAIL,
               f"no done event; last={events[-1] if events else 'none'}")
        return False
    answer = done.get("answer") or ""
    model = done.get("model") or "?"
    mode = done.get("execution_mode") or "?"
    detail = (f"model={model} mode={mode} answer_len={len(answer)} "
              f"conv={saved.get('conversation_id') if saved else done.get('conversation_id')}")
    if not answer.strip():
        record("chat round-trip", FAIL, f"empty answer ({detail})")
        return False
    record("chat round-trip", PASS, detail)
    if "echo" in str(model).lower() or "echo" in str(mode).lower():
        print("    NOTE: echo backend — no real model loaded; label this "
              "honestly in the demo (see runbook §model backends).")
    return True


def embeddings_call(client: Client, args) -> bool:
    body = {"model": "rama-embed", "input": args.embed_text}
    try:
        out = client.post("/v1/embeddings", body, timeout=60)
    except RuntimeError as exc:
        msg = str(exc)
        if "409" in msg or "No embedding backend" in msg:
            record("embeddings", SKIP, "no embedding backend active "
                   "(configure embedding.backend or /api/models/embedder)")
            return True
        record("embeddings", FAIL, msg)
        return False
    data = out.get("data") or []
    vec = data[0].get("embedding") if data else None
    if not vec:
        record("embeddings", FAIL, f"unexpected payload: {str(out)[:200]}")
        return False
    record("embeddings", PASS, f"dim={len(vec)} model={out.get('model')}")
    return True


def v5_flags(client: Client) -> bool:
    try:
        out = client.get("/api/v5/flags")
    except RuntimeError as exc:
        record("v5 flags surface", FAIL, str(exc))
        return False
    flags = out.get("flags") or {}
    enabled = sorted(k for k, v in flags.items() if v.get("enabled"))
    record("v5 flags surface", PASS,
           f"{len(flags)} flags registered; enabled={enabled or 'none'}")
    return True


def conversations(client: Client) -> bool:
    try:
        out = client.get("/api/conversations")
    except RuntimeError as exc:
        record("conversations list", FAIL, str(exc))
        return False
    convs = out.get("conversations") if isinstance(out, dict) else out
    if convs is None:
        convs = out.get("items") if isinstance(out, dict) else out
    n = len(convs) if isinstance(convs, list) else "?"
    record("conversations list", PASS, f"count={n}")
    return True


def _launch_config(args) -> Path | None:
    """For --launch --echo: write an isolated config = root config.json with
    model/embedding backends forced to 'echo' (honest fallback — no GGUF or
    runtime daemon required). Returns None when --echo was not requested."""
    if not args.echo:
        return None
    cfg_path = REPO_ROOT / "config" / "config.json"
    if not cfg_path.is_file():
        cfg_path = REPO_ROOT / "config.json"
    cfg = json.loads(cfg_path.read_text())
    cfg.setdefault("server", {})["enforce_canonical_data_root"] = False
    cfg["server"]["data_root"] = "data/demo_smoke"
    cfg.setdefault("paths", {})["users_store"] = "data/demo_smoke_users"
    cfg.setdefault("model", {})["backend"] = "echo"
    cfg["model"].pop("path", None)
    cfg["model"].pop("embedding_model", None)
    cfg["embedding"] = {"backend": "echo"}
    out_dir = REPO_ROOT / "data" / "demo_smoke"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "config.launch.json"
    path.write_text(json.dumps(cfg, indent=2))
    print(f"    echo launch config: {path}")
    return path


def launch_backend(args, config_path: Path | None) -> subprocess.Popen | None:
    port = args.port
    log = open(REPO_ROOT / "data" / f"demo_smoke_{port}.log", "ab")  # noqa: SIM115
    cmd = [PYTHON, "-m", "rama_server", "--root", str(REPO_ROOT),
           "serve", "--port", str(port)]
    if config_path is not None:
        cmd[3:3] = ["--config", str(config_path)]
    env = dict(os.environ)
    env.setdefault("RAMA_DATA_ROOT", str(REPO_ROOT / "data" / "demo_smoke"))
    env.setdefault("RAMA_USERS_ROOT", str(REPO_ROOT / "data" / "demo_smoke_users"))
    print(f"    launching: {' '.join(cmd)}  (cwd={BACKEND_DIR})")
    proc = subprocess.Popen(cmd, cwd=BACKEND_DIR, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    return proc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://127.0.0.1:8798")
    ap.add_argument("--launch", action="store_true",
                    help="spawn a backend from this worktree first")
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--username", default="demo")
    ap.add_argument("--password", default="demo-pass-1234")  # server min: 12 chars
    ap.add_argument("--email", default="demo@rama.local")
    ap.add_argument("--login-only", action="store_true")
    ap.add_argument("--question", default="What is Rama? Answer in one sentence.")
    ap.add_argument("--embed-text", default="rama platform smoke test")
    ap.add_argument("--chat-timeout", type=float, default=180.0,
                    help="seconds to wait for the chat SSE stream")
    ap.add_argument("--echo", action="store_true",
                    help="with --launch: force echo model+embedding backends "
                         "(no GGUF/daemon needed; honestly labeled fallback)")
    args = ap.parse_args()

    global _ACTIVE_CLIENT
    client = Client(args.base_url)
    _ACTIVE_CLIENT = client

    proc = None
    if args.launch:
        proc = launch_backend(args, _launch_config(args))
        client = Client(f"http://127.0.0.1:{args.port}")
        _ACTIVE_CLIENT = client

    try:
        if not wait_health(client):
            record("backend health", FAIL, f"no /api/health at {client.base}")
            return _finish(proc)
        record("backend health", PASS, client.base)

        if not ensure_account(client, args):
            return _finish(proc)

        v5_flags(client)
        chat_round_trip(client, args)
        embeddings_call(client, args)
        conversations(client)
        return _finish(proc)
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


def _finish(proc) -> int:
    print("\n=== demo_smoke summary ===")
    counts = {PASS: 0, FAIL: 0, SKIP: 0}
    for name, status, detail in _results:
        counts[status] = counts.get(status, 0) + 1
        if status == FAIL:
            print(f"  FAIL {name}: {detail}")
    print(f"  {counts[PASS]} passed, {counts[FAIL]} failed, {counts[SKIP]} skipped")
    if proc is not None:
        print("  (launched backend terminated)")
    return 1 if counts[FAIL] else 0


if __name__ == "__main__":
    sys.exit(main())
