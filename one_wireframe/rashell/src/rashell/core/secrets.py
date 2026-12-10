"""Optional OS-keyring adapter for secret preferences.

Entries are stored under the service name ``rashell:<namespace>``. Entries
written by 1.0.x used ``rama-shell-v5:<namespace>``. A read that misses the new
name falls back to the legacy name and copies the value forward, so saved
secrets survive the rename. Legacy entries are left in place on read; a delete
removes both names so a deleted secret cannot come back from the legacy entry.
"""
from __future__ import annotations

from rashell.diagnostics import debug_exception

SERVICE_PREFIX = "rashell"
LEGACY_PREFIX = "rama-shell-v5"


def _keyring():
    try:
        import keyring
    except ImportError as exc:
        debug_exception("loading optional keyring", exc)
        return None
    return keyring


def _service(prefix: str, namespace: str) -> str:
    return f"{prefix}:{namespace}"


def get_secret(namespace: str, key: str):
    kr = _keyring()
    if kr is None:
        return None
    try:
        value = kr.get_password(_service(SERVICE_PREFIX, namespace), key)
        if value is None:
            value = kr.get_password(_service(LEGACY_PREFIX, namespace), key)
            if value is not None:
                kr.set_password(_service(SERVICE_PREFIX, namespace), key, value)
        return value
    except Exception as exc:  # keyring backends expose implementation-specific failures
        debug_exception("reading keyring secret", exc)
        return None


def set_secret(namespace: str, key: str, value: str) -> bool:
    kr = _keyring()
    if kr is None:
        return False
    try:
        kr.set_password(_service(SERVICE_PREFIX, namespace), key, value)
        return True
    except Exception as exc:  # keyring backends expose implementation-specific failures
        debug_exception("writing keyring secret", exc)
        return False


def delete_secret(namespace: str, key: str) -> None:
    kr = _keyring()
    if kr is None:
        return
    for prefix in (SERVICE_PREFIX, LEGACY_PREFIX):
        try:
            kr.delete_password(_service(prefix, namespace), key)
        except Exception as exc:  # deleting a missing item is backend-specific
            debug_exception("deleting keyring secret", exc)
