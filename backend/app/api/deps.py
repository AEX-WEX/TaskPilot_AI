"""Shared FastAPI dependencies: DB session and authenticated user.

Almost every route depends on ``get_current_user``. Routes then pass that user to the services,
which filter every query by the user's id, so one user can never read another user's data.
"""
from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.errors import UnauthorizedError
from app.core.security import COOKIE_NAME, decode_access_token
from app.models.user import User

DbSession = AsyncSession


def _extract_token(request: Request) -> str | None:
    """Read the session token. The browser sends the httpOnly cookie; other clients may send a Bearer header.
    """
    token = request.cookies.get(COOKIE_NAME)
    if token:
        return token
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


async def get_current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    """Return the signed-in user, or raise 401 when the token is missing, expired or its user is gone."""
    token = _extract_token(request)
    if not token:
        raise UnauthorizedError("Sign in to continue.")
    user_id = decode_access_token(token)
    if user_id is None:
        raise UnauthorizedError("Your session is invalid or has expired. Please sign in again.", code="invalid_token")
    # A valid token is not enough: the account may have been deleted after it was issued.
    user = await db.get(User, user_id)
    if user is None:
        raise UnauthorizedError("Your session is no longer valid. Please sign in again.", code="invalid_token")
    request.state.user_id = str(user.id)
    return user


async def get_optional_user(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    """Like ``get_current_user``, but returns None instead of raising, for routes that are also public."""
    token = _extract_token(request)
    if not token:
        return None
    uid = decode_access_token(token)
    if uid is None:
        return None
    return await db.get(User, uid)
