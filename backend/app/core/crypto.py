"""Encryption for secrets stored in the database (Fernet: symmetric and tamper-proof).

Used for the AI provider API keys and for the Gmail OAuth tokens. Passwords are not handled here:
they are hashed, never encrypted (see app.core.security).
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def _fernet(raw_key: str | None = None) -> Fernet:
    """Build the cipher. Key order: ``raw_key``, then ``encryption_key``, then one derived from the app secret."""
    key = (raw_key or settings.encryption_key or "").strip()
    if key:
        try:
            return Fernet(key.encode())
        except Exception:
            # Derive a valid Fernet key from an arbitrary passphrase.
            digest = hashlib.sha256(key.encode()).digest()
            return Fernet(base64.urlsafe_b64encode(digest))
    # No key configured: derive one from the app secret, so encryption works without extra setup.
    # Changing app_secret_key then also makes the stored secrets unreadable.
    digest = hashlib.sha256(settings.app_secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(value: str, raw_key: str | None = None) -> str:
    return _fernet(raw_key).encrypt(value.encode()).decode()


def decrypt_secret(token: str | None, raw_key: str | None = None) -> str:
    """Return the plain value, or "" when it is missing or was encrypted with another key.

    Callers treat "" as "not set", so after a key change the user has to enter the secret again.
    """
    if not token:
        return ""
    try:
        return _fernet(raw_key).decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return ""


def mask_secret(value: str | None) -> str:
    """Version that is safe to show in the UI: only the last 4 characters are visible."""
    if not value:
        return ""
    if len(value) <= 4:
        return "••••"
    return f"••••••••{value[-4:]}"
