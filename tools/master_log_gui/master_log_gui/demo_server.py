"""Synthetic Rama log server for trying the GUI without the real platform.

    python -m master_log_gui.demo_server                 # serves 5174 and 8799 (demo ports — never the real Rama ports)
    python -m master_log_gui.demo_server --ports 8799

Everything it emits is made up (chat, RAG/knowledge, auth, api, browser ui events,
occasional 4xx/5xx, a slow tail). It implements the same endpoints the GUI uses.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

USERS = ["ana", "bo", "chen", "dara", "eli"]
ENDPOINTS = [  # (weight, category, method, path, base latency ms, via)
    (22, "chat", "POST", "/api/chat/stream", 900, "web"),
    (6, "chat", "GET", "/api/chat/sessions", 35, "web"),
    (18, "knowledge", "POST", "/api/knowledge/search", 180, "web"),
    (7, "knowledge", "POST", "/api/knowledge/rerank", 260, "web"),
    (3, "knowledge", "POST", "/api/knowledge/documents", 1400, "web"),
    (4, "knowledge", "GET", "/api/knowledge/documents/{n}", 28, "web"),
    (10, "api", "GET", "/api/logs", 22, "web"),
    (6, "api", "GET", "/api/health", 6, "web"),
    (4, "auth", "GET", "/api/auth/me", 9, "web"),
    (2, "auth", "POST", "/api/auth/login", 120, "web"),
    (16, "ui", "POST", "/api/logs/event", 5, "browser"),
]
UI_ACTIONS = ["ui.route_change", "ui.chat_submit", "ui.rag_source_open", "ui.upload_click", "ui.theme_toggle"]
QUERIES = ["quarterly policy summary", "how do I rotate the api key", "onboarding checklist", "refund terms", "vector index settings"]


class Store:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.next_id = 1
        self.cond = threading.Condition()

    def add(self, row: dict) -> dict:
        with self.cond:
            row["id"] = self.next_id
            self.next_id += 1
            self.rows.append(row)
            if len(self.rows) > 5000:
                del self.rows[:1000]
            self.cond.notify_all()
        return row


def synth_row(rnd: random.Random) -> dict:
    _, cat, method, path, base, via = rnd.choices(ENDPOINTS, weights=[e[0] for e in ENDPOINTS])[0]
    path = path.replace("{n}", str(rnd.randint(1, 400)))
    lat = base * rnd.lognormvariate(0, 0.55)
    if rnd.random() < 0.03:
        lat *= 6
    roll = rnd.random()
    status = 200 if roll < 0.90 else (404 if roll < 0.945 else (422 if roll < 0.965 else (401 if roll < 0.975 else 500)))
    user = rnd.choice(USERS)
    row = {"ts": time.time(), "category": cat, "method": method, "path": path, "status": status,
           "latency_ms": round(lat, 1), "user_id": f"u_{user}", "username": user, "via": via,
           "action": f"{method} {path}", "detail": None, "meta": {}}
    if cat == "knowledge" and "search" in path:
        row["meta"] = {"query": rnd.choice(QUERIES), "top_k": 5, "retrieved": rnd.randint(0, 5), "collection": "docs"}
    if cat == "chat" and "stream" in path:
        row["meta"] = {"model": "rama-chat", "tokens_out": rnd.randint(40, 900)}
    if via == "browser":
        act = rnd.choice(UI_ACTIONS)
        row.update(action=act, method=None, path=None, status=None, latency_ms=None,
                   meta={"route": rnd.choice(["/chat", "/knowledge", "/logs"]), "level": "warn" if rnd.random() < 0.05 else "info"})
    if status >= 500:
        row["detail"] = "upstream embedding service timed out"
    elif status == 422:
        row["detail"] = "validation error: query must not be empty"
    return row


def make_handler(store: Store):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):  # quiet
            pass

        def _json(self, obj, code=200, headers=()):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def _me(self):
            return {"user": {"id": "u_demo", "username": "demo"}, "csrf_token": "demo-csrf"}

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/api/auth/me":
                return self._json(self._me() if "sid=demo" in (self.headers.get("Cookie") or "") else {"user": None})
            if u.path == "/api/logs/stream":
                return self._sse()
            if u.path == "/api/logs/export":
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(["ts", "user", "via", "method", "path", "category", "action", "detail", "status", "latency_ms"])
                with store.cond:
                    for r in store.rows:
                        w.writerow([r["ts"], r["username"], r["via"], r["method"], r["path"], r["category"],
                                    r["action"], r["detail"], r["status"], r["latency_ms"]])
                b = buf.getvalue().encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                return self.wfile.write(b)
            if u.path == "/api/logs":
                n = int((q.get("limit") or ["500"])[0])
                with store.cond:
                    rows = list(reversed(store.rows[-n:]))  # newest first, like a web table
                return self._json({"logs": rows})
            self._json({"error": "not found"}, 404)

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            if self.path == "/api/auth/dev-login":
                return self._json(self._me(), headers=[("Set-Cookie", "sid=demo; Path=/")])
            if self.path == "/api/logs/event":
                try:
                    data = json.loads(body or b"{}")
                except ValueError:
                    data = {}
                store.add({"ts": time.time(), "category": data.get("category", "ui"), "action": data.get("action", "ui.event"),
                           "detail": data.get("detail"), "status": None, "method": None, "path": None,
                           "user_id": "u_demo", "username": "demo", "via": "browser", "latency_ms": None,
                           "meta": data.get("meta") or {}})
                return self._json({"ok": True})
            self._json({"error": "not found"}, 404)

        def do_DELETE(self):  # noqa: N802
            if self.headers.get("X-CSRF-Token") != "demo-csrf":
                return self._json({"error": "csrf"}, 403)
            with store.cond:
                n = len(store.rows)
                store.rows.clear()
            self._json({"removed": n})

        def _sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                with store.cond:
                    seen = store.next_id
                while True:
                    with store.cond:
                        store.cond.wait(timeout=12)
                        fresh = [r for r in store.rows if r["id"] >= seen]
                        if fresh:
                            seen = fresh[-1]["id"] + 1
                    if fresh:
                        for r in fresh:
                            self.wfile.write(b"data: " + json.dumps(r).encode() + b"\n\n")
                    else:
                        self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    return H


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Synthetic Rama log server (demo data only)")
    ap.add_argument("--ports", type=int, nargs="+", default=[5174, 8799])
    ap.add_argument("--rate", type=float, default=4.0, help="average rows per second")
    args = ap.parse_args(argv)
    store = Store()
    rnd = random.Random()
    for _ in range(300):  # backfill a few minutes of history
        r = synth_row(rnd)
        r["ts"] -= rnd.uniform(5, 600)
        store.add(r)
    store.rows.sort(key=lambda r: r["ts"])

    def pump():
        while True:
            for _ in range(rnd.choice([1, 1, 1, 2, 3, 6])):
                store.add(synth_row(rnd))
            time.sleep(rnd.expovariate(max(args.rate / 2.0, 0.1)))
    threading.Thread(target=pump, daemon=True).start()
    servers = [_Server(("127.0.0.1", p), make_handler(store)) for p in args.ports]
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    print("demo Rama log server on " + ", ".join(f"http://127.0.0.1:{p}" for p in args.ports) + "  (synthetic data)")
    try:
        servers[0].serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
