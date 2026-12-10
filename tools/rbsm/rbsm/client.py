"""Admin API client for RBSM — session auth, CSRF, snapshot polling."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:8798"

# snapshot parts -> (path template, response key)
_PARTS = {
    "overview": ("/api/admin/monitor/overview", None),
    "requests": ("/api/admin/monitor/requests?limit={limit}", "requests"),
    "sessions": ("/api/admin/monitor/sessions", "sessions"),
    "keys": ("/api/admin/monitor/keys", "keys"),
    "active": ("/api/admin/monitor/active", "active"),
    "logs": ("/api/admin/monitor/activity?limit={limit}", "logs"),
}
ALL_PARTS = tuple(_PARTS)


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class AdminClient:
    def __init__(self, base: str = DEFAULT_BASE, admin_key: str = ""):
        self.base = base.rstrip("/")
        self.csrf = ""
        self.user: dict | None = None
        self.admin_key = admin_key or os.environ.get("RBSM_ADMIN_KEY", "")
        self._creds: tuple[str, str] | None = None
        self._snapshot_broken = False
        self._opener_factory = None  # tests may inject a fake opener
        self._opener = None
        self._reset_session()

    # -- transport -------------------------------------------------------------
    def _new_opener(self):
        if self._opener_factory is not None:
            return self._opener_factory()
        import http.cookiejar
        cj = http.cookiejar.CookieJar()
        return urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(cj))

    def _open(self, method: str, path: str, body: dict | None):
        req = urllib.request.Request(f"{self.base}{path}", method=method)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
        if self.csrf and method not in ("GET", "HEAD", "OPTIONS"):
            req.add_header("X-CSRF-Token", self.csrf)
        if self.admin_key and path.startswith("/api/admin/"):
            req.add_header("X-Rama-Admin-Key", self.admin_key)
        try:
            with self._opener.open(req, data=data, timeout=15) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise ApiError(e.code, detail) from e

    def _req(self, method: str, path: str, body: dict | None = None):
        """Cookie-aware request; transparently re-auths once on 401."""
        try:
            return self._open(method, path, body)
        except ApiError as e:
            if e.status != 401:
                raise
            self._reauth()
            return self._open(method, path, body)

    # -- auth -----------------------------------------------------------------
    def _reset_session(self):
        self._opener = self._new_opener()
        self.csrf = ""
        self.user = None

    def _reauth(self):
        """Re-login after a 401: stored creds first, then dev-login."""
        self._reset_session()
        if self._creds:
            try:
                self.login(*self._creds)
                return
            except ApiError:
                pass
        try:
            self.dev_login()
        except ApiError:
            pass

    def login(self, username: str, password: str) -> dict:
        self._creds = (username, password)
        res = self._req("POST", "/api/auth/login",
                        {"username": username, "password": password})
        self.csrf = res.get("csrf_token") or self.csrf
        self.user = res.get("user")
        return res

    def dev_login(self) -> dict:
        self._creds = None
        res = self._req("POST", "/api/auth/dev-login", {})
        self.csrf = res.get("csrf_token") or self.csrf
        self.user = res.get("user")
        return res

    def me(self) -> dict | None:
        res = self._req("GET", "/api/auth/me")
        self.user = res.get("user")
        if res.get("csrf_token"):
            self.csrf = res["csrf_token"]
        return self.user

    def ensure_admin(self) -> dict:
        user = self.me()
        if not user:
            self.dev_login()
            user = self.me()
        if not (user or {}).get("is_admin"):
            raise ApiError(403, "admin account required")
        return user

    # -- data -----------------------------------------------------------------
    def _part(self, name: str, limit: int) -> dict:
        path, key = _PARTS[name]
        res = self._req("GET", path.format(limit=limit))
        if key is None:
            return {name: res}
        return {key: res.get(key, res if isinstance(res, list) else [])}

    def snapshot(self, limit: int = 60, parts: tuple | list | None = None) -> dict:
        """Fetch monitor data. `parts=None` -> try combined endpoint, fall back
        to per-part requests (and remember if it 500s). A list/tuple fetches
        only those parts — cheaper for pages that don't need everything."""
        if parts is not None and set(parts) != set(ALL_PARTS):
            snap: dict = {}
            for name in parts:
                if name in _PARTS:
                    snap.update(self._part(name, limit))
            return snap
        if not self._snapshot_broken:
            try:
                return self._req("GET",
                                  f"/api/admin/monitor/snapshot?limit={limit}")
            except ApiError as e:
                if e.status != 500:
                    raise
                self._snapshot_broken = True
        snap = {}
        for name in ALL_PARTS:
            snap.update(self._part(name, limit))
        return snap

    def get(self, path: str) -> dict:
        return self._req("GET", path)

    def post(self, path: str, body: dict | None = None) -> dict:
        return self._req("POST", path, body or {})
