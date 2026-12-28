from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def _fernet(raw_key: str | None = None) -> Fernet:
    key = (raw_key or settings.encryption_key or "").strip()
    if key:
        try:
            return Fernet(key.encode())
        except Exception:
            # Derive a valid Fernet key from an arbitrary passphrase.
            digest = hashlib.sha256(key.encode()).digest()
            return Fernet(base64.urlsafe_b64encode(digest))
    digest = hashlib.sha256(settings.app_secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(value: str, raw_key: str | None = None) -> str:
    return _fernet(raw_key).encrypt(value.encode()).decode()


def decrypt_secret(token: str | None, raw_key: str | None = None) -> str:
    if not token:
        return ""
    try:
        return _fernet(raw_key).decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return ""


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    if len(value) <= 4:
        return "••••"
    return f"••••••••{value[-4:]}"
