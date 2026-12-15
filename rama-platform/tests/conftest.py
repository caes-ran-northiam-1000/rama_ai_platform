from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings


@pytest.fixture
def healthy_disk_usage(monkeypatch):
    usage = SimpleNamespace(total=1_000_000, used=500_000, free=500_000)
    monkeypatch.setattr(
        "rama_server.sydney.integration.shutil.disk_usage",
        lambda _path: usage,
    )


def make_settings(tmp_path: Path, **server):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"], **server}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def app_factory(tmp_path):
    def build(**server):
        return create_app(make_settings(tmp_path, **server), frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def client(app_factory):
    with TestClient(app_factory()) as c:
        yield c


class User:
    def __init__(self, client: TestClient, username: str, csrf: str, cookie: str, data: dict):
        self.client, self.username, self.csrf, self.cookie, self.data = client, username, csrf, cookie, data

    def h(self, **extra):
        return {"X-CSRF-Token": self.csrf, **extra}

    def req(self, method, url, **kw):
        headers = {**self.h(), **kw.pop("headers", {})}
        # clear first: cookies.set() with no domain does NOT replace the
        # Set-Cookie-domain entry, so two rama_session cookies can coexist and
        # the server reads the wrong one (cross-user auth in tests)
        self.client.cookies.clear()
        self.client.cookies.set("rama_session", self.cookie)
        return self.client.request(method, url, headers=headers, **kw)


PASSWORD = "Correct-Horse-9-Battery"  # noqa: S105 - test fixture


def register(client: TestClient, username: str) -> User:
    client.cookies.clear()
    r = client.post("/api/auth/register", json={"first_name": "T", "last_name": "U", "username": username,
                                                "email": f"{username}@example.com", "password": PASSWORD,
                                                "confirm_password": PASSWORD})
    assert r.status_code == 200, r.text
    body = r.json()
    cookie = client.cookies.get("rama_session")
    assert cookie
    return User(client, username, body["csrf_token"], cookie, body["user"])


def sse_events(text: str) -> list[dict]:
    out = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: "):
                out.append(json.loads(line[6:]))
    return out
