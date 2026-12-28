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
    return (await db.execute(select(User).where(func.lower(User.email) == email.lower()))).scalar_one_or_none()


async def get_user(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await db.get(User, user_id)


async def register_user(db: AsyncSession, data: RegisterIn) -> User:
    if await get_user_by_email(db, data.email):
        raise ConflictError("An account with this email already exists.")
    user = User(
        email=str(data.email).lower(),
        name=data.name,
        password_hash=hash_password(data.password),
        timezone=data.timezone or "UTC",
    )
    db.add(user)
    await db.flush()
    db.add(UserPreference(user_id=user.id))
    db.add(AISetting(user_id=user.id))
    await seed_categories(db, user.id)
    await db.commit()
    await db.refresh(user)
    return user


async def authenticate(db: AsyncSession, email: str, password: str) -> User:
    user = await get_user_by_email(db, email)
    if not user or not verify_password(password, user.password_hash):
        raise UnauthorizedError("Incorrect email or password.")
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
    if not verify_password(current_password, user.password_hash):
        raise BadRequestError("Current password is incorrect.", code="invalid_password")
    user.password_hash = hash_password(new_password)
    await db.commit()


async def get_preferences(db: AsyncSession, user_id: uuid.UUID) -> UserPreference:
    pref = await db.get(UserPreference, user_id)
    if pref is None:
        pref = UserPreference(user_id=user_id)
        db.add(pref)
        await db.commit()
        await db.refresh(pref)
    return pref


async def get_ai_settings(db: AsyncSession, user_id: uuid.UUID) -> AISetting:
    ai = await db.get(AISetting, user_id)
    if ai is None:
        ai = AISetting(user_id=user_id)
        db.add(ai)
        await db.commit()
        await db.refresh(ai)
    return ai
