"""Keyring adapter tests. They load secrets.py directly, so no Qt is needed."""
import importlib.util
import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load(monkeypatch, store):
    fake = types.ModuleType("keyring")
    fake.get_password = lambda svc, key: store.get((svc, key))

    def set_password(svc, key, value):
        store[(svc, key)] = value

    def delete_password(svc, key):
        del store[(svc, key)]  # KeyError when missing, as keyring does

    fake.set_password = set_password
    fake.delete_password = delete_password
    monkeypatch.setitem(sys.modules, "keyring", fake)
    spec = importlib.util.spec_from_file_location(
        "secrets_under_test", ROOT / "src/rashell/core/secrets.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def store():
    return {}


def test_round_trip_uses_rashell_service(monkeypatch, store):
    secrets = _load(monkeypatch, store)
    assert secrets.set_secret("app", "token", "abc") is True
    assert store == {("rashell:app", "token"): "abc"}
    assert secrets.get_secret("app", "token") == "abc"


def test_legacy_value_is_read_and_copied_forward(monkeypatch, store):
    secrets = _load(monkeypatch, store)
    store[("rama-shell-v5:app", "token")] = "old"
    assert secrets.get_secret("app", "token") == "old"
    assert store[("rashell:app", "token")] == "old"
    assert ("rama-shell-v5:app", "token") in store


def test_delete_removes_legacy_copy_too(monkeypatch, store):
    secrets = _load(monkeypatch, store)
    store[("rama-shell-v5:app", "token")] = "old"
    secrets.set_secret("app", "token", "new")
    secrets.delete_secret("app", "token")
    assert store == {}
    assert secrets.get_secret("app", "token") is None


def test_missing_keyring_degrades_quietly(monkeypatch):
    monkeypatch.setitem(sys.modules, "keyring", None)  # import raises ImportError
    spec = importlib.util.spec_from_file_location(
        "secrets_nokr", ROOT / "src/rashell/core/secrets.py")
    secrets = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(secrets)
    assert secrets.get_secret("app", "token") is None
    assert secrets.set_secret("app", "token", "x") is False
    secrets.delete_secret("app", "token")  # must not raise
