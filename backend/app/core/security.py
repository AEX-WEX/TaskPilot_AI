"""Password hashing (Argon2) and login tokens (JWT).

``services/auth.py`` uses the password helpers. ``api/deps.py`` and the rate limiter read the token
to find the current user.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import settings

# Name of the login cookie.
COOKIE_NAME = "tp_token"
JWT_ALGORITHM = "HS256"
# memory_cost is in KiB (64 MB): it makes guessing stolen hashes expensive.
_hasher = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """True when the password matches. A damaged or unknown hash counts as a wrong password."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """True when the hash was made with other Argon2 settings and should be replaced at the next login."""
    try:
        return _hasher.check_needs_rehash(password_hash)
    except Exception:
        return False


def create_access_token(user_id: uuid.UUID | str, ttl_minutes: int | None = None) -> str:
    """Signed token that holds the user id and expiry. It is not stored on the server."""
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=ttl_minutes or settings.access_token_ttl_minutes)
    payload = {"sub": str(user_id), "iat": int(now.timestamp()), "exp": int(exp.timestamp())}
    return jwt.encode(payload, settings.app_secret_key, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> uuid.UUID | None:
    """Return the user id, or None when the token is expired, changed or malformed.

    Only the token is checked. The caller still has to load the user.
    """
    try:
        # The algorithm is fixed here so a token cannot choose its own.
        payload = jwt.decode(token, settings.app_secret_key, algorithms=[JWT_ALGORITHM])
        return uuid.UUID(payload["sub"])
    except Exception:
        return None
