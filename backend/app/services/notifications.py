"""In-app notifications (the bell menu): create, list and mark as read.

Rows are created by ``services.reminders`` and read through ``api/routes/settings.py``. Every query is
limited to the user's own notifications.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import utcnow
from app.models.productivity import Notification


async def create_notification(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: str,
    title: str,
    body: str = "",
    link: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    dedupe_key: str | None = None,
) -> Notification | None:
    """Create a notification; returns None when dedupe_key was already delivered. Does not commit."""
    if dedupe_key:
        existing = (await db.execute(select(Notification.id).where(Notification.dedupe_key == dedupe_key))).scalar_one_or_none()
        if existing:
            return None
    note = Notification(
        user_id=user_id,
        kind=kind,
        title=title[:200],
        body=body,
        link=link,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id else None,
        dedupe_key=dedupe_key,
    )
    # Another process may insert the same key after the check above. The savepoint undoes only this
    # insert, not the caller's transaction.
    try:
        async with db.begin_nested():
            db.add(note)
            await db.flush()
    except IntegrityError:
        return None
    return note


async def list_notifications(
    db: AsyncSession, user_id: uuid.UUID, *, unread_only: bool = False, limit: int = 50
) -> tuple[list[Notification], int]:
    """Newest notifications, plus the total number of unread ones (not only those in the list)."""
    limit = max(1, min(limit, 200))
    stmt = select(Notification).where(Notification.user_id == user_id)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    items = list((await db.execute(stmt.order_by(Notification.created_at.desc()).limit(limit))).scalars().all())
    unread = (
        await db.execute(
            select(func.count()).select_from(Notification).where(
                Notification.user_id == user_id, Notification.read_at.is_(None)
            )
        )
    ).scalar_one()
    return items, int(unread)


async def mark_read(db: AsyncSession, user_id: uuid.UUID, notification_id: uuid.UUID) -> bool:
    """Mark one as read and commit. Returns False if it does not exist or belongs to someone else."""
    note = (
        await db.execute(
            select(Notification).where(Notification.id == notification_id, Notification.user_id == user_id)
        )
    ).scalar_one_or_none()
    if not note:
        return False
    if note.read_at is None:
        note.read_at = utcnow()
        await db.commit()
    return True


async def mark_all_read(db: AsyncSession, user_id: uuid.UUID) -> int:
    """Mark everything as read and commit. Returns how many changed."""
    result = await db.execute(
        update(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )
    await db.commit()
    return int(result.rowcount or 0)
