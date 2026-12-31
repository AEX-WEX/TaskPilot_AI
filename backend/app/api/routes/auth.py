"""Accounts and sign-in (/auth).

The session is a signed token in an httpOnly cookie, so page scripts cannot read it. The server
keeps no session list: signing out only removes the cookie from the browser.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import UnauthorizedError
from app.core.security import COOKIE_NAME, create_access_token
from app.models.user import User
from app.schemas.auth import LoginIn, PasswordChangeIn, RegisterIn, UserOut, UserUpdate
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_cookie(response: Response, user: User) -> None:
    """Create a new token for the user and put it in the session cookie."""
    token = create_access_token(user.id)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        # The cookie and the token inside it expire at the same time.
        max_age=settings.access_token_ttl_minutes * 60,
        httponly=True,
        secure=bool(settings.cookie_secure),
        # Lax: other sites cannot use the cookie in background POST requests (CSRF protection), while normal
        # links to the app still work.
        samesite="lax",
        path="/",
    )


# Creates the account with default settings and categories, and signs the user in.
@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(data: RegisterIn, response: Response, db: AsyncSession = Depends(get_db)):
    user = await auth_service.register_user(db, data)
    _set_cookie(response, user)
    return user


# A wrong password and an unknown email give the same 401 error, so it does not reveal who has an account.
@router.post("/login", response_model=UserOut)
async def login(data: LoginIn, response: Response, db: AsyncSession = Depends(get_db)):
    user = await auth_service.authenticate(db, str(data.email), data.password)
    _set_cookie(response, user)
    return user


# No sign-in needed: clearing the cookie must also work when the session has expired.
@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    # A returned Response replaces the injected one, so copy the header that clears the cookie.
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=dict(response.headers))


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user


@router.patch("/me", response_model=UserOut)
async def update_me(data: UserUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await auth_service.update_profile(db, user, name=data.name, timezone=data.timezone)


# Needs the current password. Sessions that are already open stay valid until their token expires.
@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(data: PasswordChangeIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await auth_service.change_password(db, user, data.current_password, data.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Same result as /auth/me.
@router.get("/session", response_model=UserOut)
async def session(user: User = Depends(get_current_user)):
    return user
