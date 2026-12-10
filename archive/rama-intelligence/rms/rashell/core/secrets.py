"""Optional OS-keyring adapter for secret preferences."""
from __future__ import annotations

def get_secret(namespace: str, key: str):
    try:
        import keyring
        return keyring.get_password(f"rama-shell-v5:{namespace}", key)
    except Exception:
        return None

def set_secret(namespace: str, key: str, value: str) -> bool:
    try:
        import keyring
        keyring.set_password(f"rama-shell-v5:{namespace}", key, value)
        return True
    except Exception:
        return False

def delete_secret(namespace: str, key: str) -> None:
    try:
        import keyring
        keyring.delete_password(f"rama-shell-v5:{namespace}", key)
    except Exception:
        pass
