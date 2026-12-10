"""Authenticated Rama API client and credential storage."""
from __future__ import annotations

import http.cookiejar
import json
import threading
import urllib.error
import urllib.request

from PySide6.QtCore import QSettings

from .core import KEYRING_SERVICE

try:  # optional secure token storage
    import keyring  # type: ignore
except Exception:  # pragma: no cover
    keyring = None

class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class ApiClient:
    """Thread-safe client with session reuse. Dev-login only when dev_mode is on."""

    def __init__(self, timeout: int = 120):
        self.timeout = timeout
        self.base_url = ""
        self.dev_mode = False
        self.token = ""
        self._jar = http.cookiejar.CookieJar()
        self._csrf = ""
        self._lock = threading.RLock()

    def configure(self, base_url: str, dev_mode: bool, token: str):
        with self._lock:
            new = (base_url.rstrip("/"), bool(dev_mode), token.strip())
            if new != (self.base_url, self.dev_mode, self.token):
                self.base_url, self.dev_mode, self.token = new
                self.reset_session()

    def reset_session(self):
        self._jar = http.cookiejar.CookieJar()
        self._csrf = ""

    def _send(self, path: str, body: dict | None, method: str):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if self._csrf:
            headers["X-CSRF-Token"] = self._csrf
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._jar))
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=headers, method=method)
        try:
            with opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                detail = ""
            raise ApiError(f"HTTP {exc.code} {exc.reason}: {detail}".strip(),
                           exc.code) from exc
        except urllib.error.URLError as exc:
            raise ApiError(f"Cannot reach {self.base_url}: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise ApiError(f"Network error: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ApiError(f"Server returned invalid JSON: {exc}") from exc

    def _login(self):
        result = self._send("/api/auth/dev-login", {}, "POST")
        self._csrf = str(result.get("csrf_token") or "")

    def request(self, path: str, body: dict | None = None, method: str = "POST"):
        with self._lock:
            if not self.base_url:
                raise ApiError("Rama server URL is empty.")
            if not self.token and not self.dev_mode:
                raise ApiError(
                    "No credentials: enter an API token or enable Dev mode "
                    "(development servers only).")
            if not self.token and not self._csrf:
                self._login()
            try:
                return self._send(path, body, method)
            except ApiError as exc:
                if exc.status in (401, 403) and not self.token:
                    self.reset_session()
                    self._login()
                    return self._send(path, body, method)
                raise


def load_token() -> str:
    settings = QSettings("Rama", "VectorStoreGUI")
    legacy_value = str(settings.value("api_token", "") or "")
    settings.remove("api_token")
    if keyring is not None:
        try:
            value = keyring.get_password(KEYRING_SERVICE, "api_token")
            if value:
                return value
        except Exception as exc:
            raise RuntimeError(
                "Could not read the API token from the system keyring. "
                "Check keyring access, then re-enter the token.") from exc
    if legacy_value:
        raise RuntimeError(
            "A previously saved plaintext API token was removed. "
            "Install/enable a system keyring and re-enter the token.")
    return ""


def store_token(token: str) -> None:
    QSettings("Rama", "VectorStoreGUI").remove("api_token")
    if not token:
        if keyring is not None:
            try:
                if keyring.get_password(KEYRING_SERVICE, "api_token") is not None:
                    keyring.delete_password(KEYRING_SERVICE, "api_token")
            except Exception as exc:
                raise RuntimeError(
                    "Could not remove the API token from the system keyring.") from exc
        return
    if keyring is None:
        raise RuntimeError(
            "A system keyring is unavailable. The API token was not saved.")
    try:
        keyring.set_password(KEYRING_SERVICE, "api_token", token)
    except Exception as exc:
        raise RuntimeError(
            "Could not save the API token to the system keyring. "
            "The token was not saved in application settings.") from exc
