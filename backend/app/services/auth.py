"""User accounts: registration, login check, profile, password, and per-user settings rows.

Used by the /auth routes. get_preferences and get_ai_settings are also used by many other services.
Tokens are handled in app/core/security.py, not here.
"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, UnauthorizedError
from app.core.security import hash_password, needs_rehash, verify_password
from app.models.user import AISetting, User, UserPreference
from app.schemas.auth import RegisterIn
from app.services.taxonomy import seed_categories


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    """Find a user by email, ignoring upper and lower case."""
    return (await db.execute(select(User).where(func.lower(User.email) == email.lower()))).scalar_one_or_none()


async def get_user(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await db.get(User, user_id)


async def register_user(db: AsyncSession, data: RegisterIn) -> User:
    """Create the user with default preferences, AI settings and categories, in one commit.

    Raises 409 if the email is taken.
    """
    if await get_user_by_email(db, data.email):
        raise ConflictError("An account with this email already exists.")
    user = User(
        email=str(data.email).lower(),
        name=data.name,
        password_hash=hash_password(data.password),
        timezone=data.timezone or "UTC",
    )
    db.add(user)
    # Send the insert now, so the rows below can point to an existing user.
    await db.flush()
    db.add(UserPreference(user_id=user.id))
    db.add(AISetting(user_id=user.id))
    await seed_categories(db, user.id)
    await db.commit()
    await db.refresh(user)
    return user


async def authenticate(db: AsyncSession, email: str, password: str) -> User:
    """Return the user if the password is right. Raises 401 otherwise."""
    user = await get_user_by_email(db, email)
    if not user or not verify_password(password, user.password_hash):
        # Same message for both cases, so it does not tell if an email is registered.
        raise UnauthorizedError("Incorrect email or password.")
    # The hash settings changed since this hash was made. Only at login do we have the
    # plain password to renew it.
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        await db.commit()
    return user


async def update_profile(db: AsyncSession, user: User, *, name: str | None, timezone: str | None) -> User:
    if name is not None:
        user.name = name
    if timezone is not None:
        user.timezone = timezone
    await db.commit()
    await db.refresh(user)
    return user


async def change_password(db: AsyncSession, user: User, current_password: str, new_password: str) -> None:
    """Set a new password after checking the current one. Commits."""
    if not verify_password(current_password, user.password_hash):
        raise BadRequestError("Current password is incorrect.", code="invalid_password")
    user.password_hash = hash_password(new_password)
    await db.commit()


async def get_preferences(db: AsyncSession, user_id: uuid.UUID) -> UserPreference:
    """The user's preferences. Creates the default row if missing, and that commits the session."""
    pref = await db.get(UserPreference, user_id)
    if pref is None:
        pref = UserPreference(user_id=user_id)
        db.add(pref)
        await db.commit()
        await db.refresh(pref)
    return pref


async def get_ai_settings(db: AsyncSession, user_id: uuid.UUID) -> AISetting:
    """The user's AI settings. Creates the default row if missing, and that commits the session."""
    ai = await db.get(AISetting, user_id)
    if ai is None:
        ai = AISetting(user_id=user_id)
        db.add(ai)
        await db.commit()
        await db.refresh(ai)
    return ai
