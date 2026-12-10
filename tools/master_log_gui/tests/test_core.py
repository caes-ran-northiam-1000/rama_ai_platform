import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from master_log_gui.client import LogClient, LogRow, row_from_api, rows_from_payload
from master_log_gui.export import format_line, to_csv, to_curl, to_ndjson
from master_log_gui.query import Ctx, parse, tokenize
from master_log_gui.stats import RateTracker, endpoint_table, percentile, summarize


def mk(i=1, **kw):
    base = dict(id=i, ts=time.time(), category="api", action="GET /api/logs", detail=None,
                status=200, method="GET", path="/api/logs", user_id="u1", username="ana",
                via="web", latency_ms=42.0, meta={})
    base.update(kw)
    return LogRow(**base)


class QueryTests(unittest.TestCase):
    def test_tokenize(self):
        self.assertEqual(tokenize('a "b c" path:"/x y" /re x/'), ["a", "b c", "path:/x y", "/re x/"])

    def test_levels_and_status(self):
        e, w, ok = mk(status=503), mk(status=404), mk(status=200)
        self.assertTrue(parse("level:error").matches(e))
        self.assertFalse(parse("level:error").matches(w))
        self.assertTrue(parse("level:error,warn").matches(w))
        self.assertTrue(parse("status:5xx").matches(e))
        self.assertTrue(parse("status:>=400").matches(w))
        self.assertTrue(parse("status:400..499").matches(w))
        self.assertFalse(parse("status:400..499").matches(ok))
        self.assertTrue(parse("is:failed").matches(w))
        self.assertTrue(parse("is:ok").matches(ok))

    def test_latency_units(self):
        r = mk(latency_ms=1200)
        self.assertTrue(parse("latency:>1s").matches(r))
        self.assertTrue(parse("latency:>=1200").matches(r))
        self.assertFalse(parse("latency:<500").matches(r))
        self.assertFalse(parse("latency:>500").matches(mk(latency_ms=None)))
        self.assertTrue(parse("is:slow").matches(r))

    def test_text_fields_and_negation(self):
        r = mk(category="knowledge", action="POST /api/rag/query", method="POST",
               path="/api/rag/query", username="Bo")
        self.assertTrue(parse("cat:knowledge").matches(r))
        self.assertTrue(parse("cat:chat,knowledge").matches(r))
        self.assertTrue(parse("-cat:chat").matches(r))
        self.assertTrue(parse("path:/api/rag").matches(r))
        self.assertTrue(parse("method:post user:bo").matches(r))
        self.assertTrue(parse("rag/query").matches(r))
        self.assertFalse(parse("!rag").matches(r))
        self.assertTrue(parse(r"/rag\/q\w+y/").matches(r))

    def test_age_origin_pinned(self):
        now = 1000.0
        r = mk(ts=now - 120, via="browser")
        ctx = Ctx(now=now, pinned={r.key})
        self.assertTrue(parse("age:<5m").matches(r, ctx))
        self.assertTrue(parse("since:5m").matches(r, ctx))
        self.assertFalse(parse("age:<1m").matches(r, ctx))
        self.assertTrue(parse("origin:fe").matches(r, ctx))
        self.assertTrue(parse("is:pinned").matches(r, ctx))
        self.assertFalse(parse("is:pinned").matches(mk(), ctx))

    def test_errors_are_reported_not_raised(self):
        q = parse("level:loud status:abc nofield:x /(/")
        self.assertTrue(q.errors)
        self.assertEqual(parse("level:").preds, [])


class StatsExportTests(unittest.TestCase):
    def test_percentile_summary(self):
        self.assertEqual(percentile([1, 2, 3, 4, 5], 50), 3)
        s = summarize([mk(status=200, latency_ms=10), mk(status=500, latency_ms=30)])
        self.assertEqual(s["count"], 2)
        self.assertEqual(s["errors"], 1)
        self.assertAlmostEqual(s["err_pct"], 50.0)

    def test_endpoint_grouping(self):
        rows = [mk(path="/api/doc/123", action="GET /api/doc/123"),
                mk(path="/api/doc/456", action="GET /api/doc/456", status=500)]
        t = endpoint_table(rows)
        self.assertEqual(len(t), 1)
        self.assertEqual(t[0]["key"], "GET /api/doc/:id")
        self.assertEqual(t[0]["errors"], 1)

    def test_rate_tracker(self):
        rt = RateTracker()
        rt.push(3, now=100.2)
        rt.push(2, now=100.9)
        rt.push(1, now=102.0)
        self.assertEqual(rt.series(4, now=102.5), [0, 5, 0, 1])
        self.assertEqual(rt.series(3, now=102.0), [5, 0, 1])

    def test_export(self):
        r = mk(action="POST /api/chat", method="POST", path="/api/chat", detail='say "hi", ok')
        self.assertIn("POST /api/chat", to_csv([r]))
        self.assertEqual(len(to_ndjson([r, r]).strip().splitlines()), 2)
        self.assertIn("curl", to_curl(r, "http://x:1/"))
        self.assertIsNone(to_curl(mk(method=None, path=None, action="ui.click"), "http://x"))
        self.assertIn("@ana", format_line(r))

    def test_display_parses_verb_from_action(self):
        r = mk(method=None, path=None, action="DELETE /api/x")
        self.assertEqual(r.display, ("DELETE", "/api/x"))
        self.assertEqual(r.origin, "BE")
        self.assertEqual(mk(via="Browser").origin, "FE")
        self.assertEqual(mk(status=None, meta={"level": "warn"}).level, "warning")

    def test_payload_shapes(self):
        raw = {"id": 1, "ts": 1.0, "category": "ui", "action": "click"}
        self.assertEqual(len(rows_from_payload({"logs": [raw, raw]})), 2)
        self.assertEqual(len(rows_from_payload({"log": raw})), 1)
        self.assertEqual(len(rows_from_payload(raw)), 1)
        self.assertEqual(rows_from_payload({"nope": 1}), [])
        self.assertEqual(row_from_api({"status": "x"}).status, None)


class _H(BaseHTTPRequestHandler):
    purged = 0
    stream_path = ""

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200, headers=()):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/auth/me":
            if "sid=1" in (self.headers.get("Cookie") or ""):
                return self._json({"user": {"id": "u"}, "csrf_token": "tok"})
            return self._json({"user": None})
        if self.path.startswith("/api/logs/stream"):
            type(self).stream_path = self.path
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            w = self.wfile
            w.write(b": hello\n\n")
            w.write(b"data: " + json.dumps({"id": 7, "ts": 5.0, "category": "chat", "action": "x"}).encode() + b"\n\n")
            w.write(b"data: {bad json\n\n")
            w.write(b"data: " + json.dumps({"id": 8, "ts": 6.0, "category": "ui", "action": "y"}).encode() + b"\n\n")
            w.flush()
            return  # close -> client must raise ConnectionError
        if self.path.startswith("/api/logs"):
            return self._json({"logs": [{"id": 1, "ts": 2.0, "category": "api", "action": "a"},
                                        {"id": 2, "ts": 1.0, "category": "api", "action": "b"}]})
        self._json({}, 404)

    def do_POST(self):
        if self.path == "/api/auth/dev-login":
            return self._json({"user": {"id": "u"}, "csrf_token": "tok"}, headers=[("Set-Cookie", "sid=1; Path=/")])
        self._json({}, 404)

    def do_DELETE(self):
        if self.headers.get("X-CSRF-Token") != "tok":
            return self._json({"error": "csrf"}, 403)
        self._json({"removed": 2})


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_session_list_clear(self):
        c = LogClient(self.url)
        rows = c.list_logs()
        self.assertEqual([r.id for r in rows], [1, 2])
        self.assertEqual(c._csrf, "tok")
        self.assertEqual(c.clear_own(), 2)

    def test_stream_parses_and_reconnect_signal(self):
        c = LogClient(self.url)
        c.list_logs()
        got, opened, beats = [], [], []
        with self.assertRaises(ConnectionError):
            c.stream(got.extend, threading.Event(), on_open=lambda: opened.append(1),
                     on_beat=lambda: beats.append(1))
        self.assertEqual([r.id for r in got], [7, 8])
        self.assertIn("after_id=2", _H.stream_path)
        self.assertEqual(c._last_log_id, 8)
        with self.assertRaises(ConnectionError):
            c.stream(lambda _rows: None, threading.Event())
        self.assertIn("after_id=8", _H.stream_path)
        self.assertTrue(opened and beats)

    def test_poll_once_dedupes(self):
        c = LogClient(self.url)
        seen = set()
        first = list(c.poll_once(seen))
        self.assertEqual([r.id for r in first], [2, 1])
        self.assertEqual(list(c.poll_once(seen)), [])

    def test_connection_refused(self):
        with self.assertRaises(ConnectionError):
            LogClient("http://127.0.0.1:9").list_logs()


if __name__ == "__main__":
    unittest.main()
