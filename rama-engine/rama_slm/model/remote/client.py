"""Named remote inference connections — config + health, no credentials in registry."""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path


class RemoteConnection:
    def __init__(self, name: str, url: str, engine: str,
                 api_key_env: str | None = None, timeout: int = 30) -> None:
        self.name = name
        self.url = url.rstrip("/")
        self.engine = engine
        self.api_key_env = api_key_env  # env var NAME, not the secret
        self.timeout = timeout
        self._last_health: dict = {}

    def health(self) -> dict:
        try:
            req = urllib.request.Request(f"{self.url}/api/version" if self.engine == "ollama" else f"{self.url}/health",
                                         headers=self._headers())
            with urllib.request.urlopen(req, timeout=5) as r:
                self._last_health = {"ok": True, "at": time.time(), "status": r.status}
        except Exception as e:
            self._last_health = {"ok": False, "at": time.time(), "error": str(e)}
        return self._last_health

    def _headers(self) -> dict:
        import os
        h = {"Content-Type": "application/json"}
        if self.api_key_env and os.environ.get(self.api_key_env):
            h["Authorization"] = f"Bearer {os.environ[self.api_key_env]}"
        return h


class ConnectionManager:
    """Persistent named connections stored without secrets."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except Exception:
                pass
        return {}

    def _save(self, data: dict) -> None:
        self.path.write_text(json.dumps(data, indent=2))

    def add(self, conn: RemoteConnection) -> None:
        data = self._load()
        data[conn.name] = {"url": conn.url, "engine": conn.engine,
                           "api_key_env": conn.api_key_env, "timeout": conn.timeout}
        self._save(data)

    def get(self, name: str) -> RemoteConnection | None:
        d = self._load().get(name)
        if not d:
            return None
        return RemoteConnection(name, d["url"], d["engine"], d.get("api_key_env"), d.get("timeout", 30))

    def list(self) -> list[dict]:
        return [{"name": k, **v} for k, v in self._load().items()]
