"""Tests for rbsm.client — fake urllib opener, no network."""

import io
import json
import unittest
import urllib.error

from rbsm.client import AdminClient, ApiError


class FakeResp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code):
    return urllib.error.HTTPError("http://test", code, "err", {},
                                   io.BytesIO(b"denied"))


class FakeOpener:
    """Stands in for urllib.request.build_opener() result."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []  # (url, method, headers-dict)

    def open(self, req, data=None, timeout=None):
        self.calls.append((req.full_url, req.get_method(), dict(req.headers)))
        out = self.handler(req.full_url, req.get_method())
        if isinstance(out, Exception):
            raise out
        return FakeResp(out)


def make_client(handler):
    fake = FakeOpener(handler)
    c = AdminClient("http://test")
    c._opener_factory = lambda: fake  # survives _reset_session on re-auth
    c._reset_session()
    return c


class TestAuth(unittest.TestCase):
    def test_login_sets_csrf_and_sends_it_on_post(self):
        def handler(url, method):
            if url.endswith("/api/auth/login"):
                return {"csrf_token": "tok123", "user": {"username": "a"}}
            return {"ok": True}
        c = make_client(handler)
        c.login("a", "pw")
        self.assertEqual(c.csrf, "tok123")
        self.assertEqual(c._creds, ("a", "pw"))
        c.post("/api/admin/monitor/kick", {"user_id": "u"})
        url, method, headers = c._opener.calls[-1]
        self.assertEqual(method, "POST")
        self.assertTrue(any("csrf" in k.lower() for k in headers))
        self.assertIn("tok123", " ".join(headers.values()))

    def test_401_reauth_with_stored_creds_then_retry(self):
        state = {"me_calls": 0}

        def handler(url, method):
            if url.endswith("/api/auth/login"):
                return {"csrf_token": "t2", "user": {"username": "a"}}
            if url.endswith("/api/auth/me"):
                state["me_calls"] += 1
                if state["me_calls"] == 1:
                    return http_error(401)
                return {"user": {"username": "a", "is_admin": True}}
            return {}
        c = make_client(handler)
        c.login("a", "pw")
        n_before = len(c._opener.calls)
        user = c.me()
        self.assertEqual(user["username"], "a")
        # me(401) -> login -> me(ok): 3 requests after initial login
        urls = [u for u, _, _ in c._opener.calls[n_before:]]
        self.assertEqual(len(urls), 3)
        self.assertTrue(urls[0].endswith("/api/auth/me"))
        self.assertTrue(urls[1].endswith("/api/auth/login"))
        self.assertTrue(urls[2].endswith("/api/auth/me"))

    def test_401_falls_back_to_dev_login(self):
        state = {"me_calls": 0}

        def handler(url, method):
            if url.endswith("/api/auth/dev-login"):
                return {"csrf_token": "d", "user": {"is_admin": True}}
            if url.endswith("/api/auth/me"):
                state["me_calls"] += 1
                if state["me_calls"] == 1:
                    return http_error(401)
                return {"user": {"is_admin": True}}
            return {}
        c = make_client(handler)
        user = c.me()
        self.assertTrue(user["is_admin"])
        urls = [u for u, _, _ in c._opener.calls]
        self.assertTrue(any(u.endswith("/api/auth/dev-login") for u in urls))


PART_PAYLOADS = {
    "overview": {"version": "9.9", "uptime_s": 5},
    "requests": {"requests": [{"id": "r1"}]},
    "sessions": {"sessions": [{"user_id": "u1"}]},
    "keys": {"keys": [{"key_id": "k1"}]},
    "active": {"active": [{"request_id": "r1"}]},
    "logs": {"logs": [{"ts": "t"}]},
}

PART_URLS = {
    "overview": "/api/admin/monitor/overview",
    "requests": "/api/admin/monitor/requests?limit=7",
    "sessions": "/api/admin/monitor/sessions",
    "keys": "/api/admin/monitor/keys",
    "active": "/api/admin/monitor/active",
    "logs": "/api/admin/monitor/activity?limit=7",
}


class TestSnapshot(unittest.TestCase):
    def test_combined_snapshot_used_when_healthy(self):
        def handler(url, method):
            if "snapshot" in url:
                return {"overview": {"version": "1"}, "requests": []}
            raise AssertionError(f"unexpected call {url}")
        c = make_client(handler)
        snap = c.snapshot(limit=7)
        self.assertEqual(snap["overview"]["version"], "1")
        self.assertEqual(len(c._opener.calls), 1)

    def test_subset_parts_fetches_only_requested(self):
        def handler(url, method):
            for name, path in PART_URLS.items():
                if url.endswith(path):
                    return PART_PAYLOADS[name]
            raise AssertionError(f"unexpected call {url}")
        c = make_client(handler)
        snap = c.snapshot(limit=7, parts=("sessions", "keys"))
        self.assertEqual(snap["sessions"], [{"user_id": "u1"}])
        self.assertEqual(snap["keys"], [{"key_id": "k1"}])
        urls = [u for u, _, _ in c._opener.calls]
        self.assertEqual(len(urls), 2)
        self.assertTrue(all("snapshot" not in u for u in urls))

    def test_empty_parts_returns_empty_without_http(self):
        c = make_client(lambda u, m: (_ for _ in ()).throw(AssertionError(u)))
        self.assertEqual(c.snapshot(parts=()), {})
        self.assertEqual(c._opener.calls, [])

    def test_500_falls_back_to_parts_and_sticks(self):
        def handler(url, method):
            if "snapshot" in url:
                return http_error(500)
            for name, path in PART_URLS.items():
                if url.endswith(path):
                    return PART_PAYLOADS[name]
            raise AssertionError(f"unexpected call {url}")
        c = make_client(handler)
        snap = c.snapshot(limit=7)
        self.assertEqual(snap["overview"]["version"], "9.9")
        self.assertEqual(snap["requests"], [{"id": "r1"}])
        self.assertEqual(snap["logs"], [{"ts": "t"}])
        n_snapshot_calls = sum(1 for u, _, _ in c._opener.calls if "snapshot" in u)
        self.assertEqual(n_snapshot_calls, 1)
        # second call must not retry the broken combined endpoint
        c.snapshot(limit=7)
        n_snapshot_calls = sum(1 for u, _, _ in c._opener.calls if "snapshot" in u)
        self.assertEqual(n_snapshot_calls, 1)


if __name__ == "__main__":
    unittest.main()
