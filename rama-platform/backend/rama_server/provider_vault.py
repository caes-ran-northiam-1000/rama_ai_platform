"""Encryption helpers for provider API keys stored in the platform database."""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


def _cipher(secret_key: str | bytes) -> Fernet:
    secret = secret_key.encode("utf-8") if isinstance(secret_key, str) else secret_key
    derived = base64.urlsafe_b64encode(
        hashlib.sha256(b"rama-provider-credentials:v1:" + secret).digest())
    return Fernet(derived)


def encrypt_provider_key(secret_key: str | bytes, api_key: str) -> str:
    return _cipher(secret_key).encrypt(api_key.strip().encode("utf-8")).decode("ascii")


def decrypt_provider_key(secret_key: str | bytes, encrypted_key: str) -> str:
    return _cipher(secret_key).decrypt(encrypted_key.encode("ascii")).decode("utf-8")


__all__ = ["InvalidToken", "decrypt_provider_key", "encrypt_provider_key"]
