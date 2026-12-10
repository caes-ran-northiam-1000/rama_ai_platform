"""Tests for ``rama_server.v4.secrets`` — SecretVault.

Spec basis:
- ADR-V4-07 (``docs/v4/IMPLEMENTATION_PLAN.md``): provider keys resolve via
  ``secret_ref`` -> env/settings vault; plaintext never in DB, logs or
  client bundles.
- ``openweb_owis/04_DATA_CONTRACTS/DOMAIN_EVENTS.md``: no credentials in
  event payloads.
- ``secrets.py`` docstring contract: ``env:NAME``, ``settings:path.key``,
  ``file:/abs/path`` refs; TTL cache; ``redact()`` scrubs resolved values;
  ``repr`` never leaks.

Uses ``tmp_path`` for ``file:`` refs and ``monkeypatch`` for env vars.
"""
from __future__ import annotations

import pytest

from conftest_v4 import require_v4

mod = require_v4("secrets")

SecretVault = getattr(mod, "SecretVault", None)
SecretError = getattr(mod, "SecretError", Exception)
SecretNotFound = getattr(mod, "SecretNotFound", SecretError)
SecretRefError = getattr(mod, "SecretRefError", SecretError)
default_vault = getattr(mod, "default_vault", None)

pytestmark = pytest.mark.skipif(SecretVault is None,
                                reason="v4.secrets.SecretVault not landed")


@pytest.fixture
def vault():
    return SecretVault(cache_ttl=60)


# ------------------------------------------------------------- resolution


def test_resolve_env_ref(vault, monkeypatch):
    monkeypatch.setenv("V4_TEST_SECRET", "s3cr3t-value")
    assert vault.resolve("env:V4_TEST_SECRET") == "s3cr3t-value"


def test_resolve_env_missing_raises(vault, monkeypatch):
    monkeypatch.delenv("V4_TEST_MISSING", raising=False)
    with pytest.raises(SecretNotFound):
        vault.resolve("env:V4_TEST_MISSING")
    assert vault.try_resolve("env:V4_TEST_MISSING") is None


def test_malformed_ref_rejected(vault):
    with pytest.raises(SecretRefError):
        vault.resolve("not-a-ref")
    with pytest.raises(SecretRefError):
        vault.resolve("")
    with pytest.raises(SecretRefError):
        vault.resolve("ftp://example.com/secret")


def test_file_ref_requires_absolute_path(vault, tmp_path):
    rel = tmp_path / "rel_secret"
    rel.write_text("value")
    # Relative path must be rejected even though the file exists.
    with pytest.raises(SecretRefError):
        vault.resolve(f"file:{rel.name}")


def test_file_ref_reads_and_strips(vault, tmp_path):
    secret_file = tmp_path / "tok"
    secret_file.write_text("  file-secret-value\n")
    assert vault.resolve(f"file:{secret_file}") == "file-secret-value"


def test_file_ref_missing_raises(vault, tmp_path):
    with pytest.raises(SecretNotFound):
        vault.resolve(f"file:{tmp_path}/does_not_exist")


def test_file_ref_empty_raises(vault, tmp_path):
    empty = tmp_path / "empty"
    empty.write_text("   \n")
    with pytest.raises(SecretNotFound):
        vault.resolve(f"file:{empty}")


def test_resolve_caches_within_ttl(vault, monkeypatch):
    monkeypatch.setenv("V4_TEST_CACHE", "cached-value")
    assert vault.resolve("env:V4_TEST_CACHE") == "cached-value"
    # Change env; cache still serves old value until TTL/invalidate.
    monkeypatch.setenv("V4_TEST_CACHE", "rotated-value")
    assert vault.resolve("env:V4_TEST_CACHE") == "cached-value"
    vault.invalidate("env:V4_TEST_CACHE")
    assert vault.resolve("env:V4_TEST_CACHE") == "rotated-value"


def test_clear_drops_cache(vault, monkeypatch):
    monkeypatch.setenv("V4_TEST_CLEAR", "v1")
    assert vault.resolve("env:V4_TEST_CLEAR") == "v1"
    vault.clear()
    monkeypatch.setenv("V4_TEST_CLEAR", "v2")
    assert vault.resolve("env:V4_TEST_CLEAR") == "v2"


# --------------------------------------------------------------- redaction


def test_redact_scrubs_resolved_values(vault, monkeypatch):
    monkeypatch.setenv("V4_TEST_REDACT", "topsecret123")
    vault.resolve("env:V4_TEST_REDACT")
    text = "call failed with key topsecret123 in header"
    out = vault.redact(text)
    assert "topsecret123" not in out
    assert "***" in out


def test_redact_only_after_resolution(vault):
    # Unresolved values are unknown to the vault — nothing to scrub.
    assert vault.redact("nothing resolved yet") == "nothing resolved yet"


def test_repr_never_leaks_secret(vault, monkeypatch):
    monkeypatch.setenv("V4_TEST_REPR", "leak-me-not")
    vault.resolve("env:V4_TEST_REPR")
    assert "leak-me-not" not in repr(vault)
    assert "leak-me-not" not in str(vault)


# ------------------------------------------------------- settings section


def test_resolve_key_via_settings_section():
    class FakeSettings:
        raw = {"secrets": {"hn_api": "env:V4_TEST_HN"}}

    vault = SecretVault(FakeSettings())
    # Without the env var set, resolve_key returns None (not configured).
    assert vault.resolve_key("hn_api") is None
    assert vault.resolve_key("missing_name") is None


def test_resolve_key_settings_path_ref():
    class FakeSettings:
        raw = {"secrets": {"db_token": "settings:db.token"},
               "db": {"token": "settings-secret"}}

    vault = SecretVault(FakeSettings())
    assert vault.resolve_key("db_token") == "settings-secret"


# ------------------------------------------------------------ default vault


def test_default_vault_constructible():
    if default_vault is None:
        pytest.skip("default_vault not exported")
    v = default_vault(settings=None)
    assert isinstance(v, SecretVault)
