"""Trash: soft-deleted tasks and job applications that can be restored until they expire.

Trashed rows keep their data but have ``deleted_at`` set. ``app.core.db`` hides them from every ORM
query, so the code here opts back in with ``INCLUDE_TRASHED``.

Used by the trash API and by the task and job services instead of a real delete. The scheduler calls
``purge_expired`` to remove old items for good.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import INCLUDE_TRASHED
from app.core.timeutil import ensure_utc, utcnow
from app.models.job import JobApplication
from app.models.task import Attachment, Task
from app.models.user import User
from app.services import reminders
from app.services.auth import get_preferences


async def _subtasks(db: AsyncSession, parent_ids: list[uuid.UUID]) -> list[Task]:
    """Subtasks of these tasks, trashed or not."""
    if not parent_ids:
        return []
    stmt = select(Task).where(Task.parent_id.in_(parent_ids)).execution_options(**INCLUDE_TRASHED)
    return list((await db.execute(stmt)).scalars().unique().all())


async def _trashed(db: AsyncSession, model, user_id: uuid.UUID, ids: list[uuid.UUID] | None = None) -> list:
    """The user's trashed rows of one model, newest first. ``ids=None`` means all of them."""
    stmt = select(model).where(model.user_id == user_id, model.deleted_at.is_not(None))
    if ids is not None:
        stmt = stmt.where(model.id.in_(ids))
    stmt = stmt.order_by(model.deleted_at.desc()).execution_options(**INCLUDE_TRASHED)
    return list((await db.execute(stmt)).scalars().unique().all())


async def trash_tasks(db: AsyncSession, user: User, tasks: list[Task], detail: str) -> int:
    """Move tasks to the trash together with their subtasks. Commits."""
    # Imported here because services.tasks imports this module (circular import).
    from app.services.tasks import log_activity

    now = utcnow()
    subs = await _subtasks(db, [t.id for t in tasks])
    # The dict removes duplicates: a selected subtask can also come in through its parent.
    for t in {t.id: t for t in [*tasks, *subs]}.values():
        if t.deleted_at is None:
            # Subtasks share the parent's timestamp, which is how a restore finds them again.
            t.deleted_at = now
            await reminders.remove_task_reminders(db, t.id)
    for t in tasks:
        await log_activity(db, user.id, t.id, t.title, "deleted", detail)
    await db.commit()
    return len(tasks)


async def trash_jobs(db: AsyncSession, jobs: list[JobApplication]) -> int:
    """Move job applications to the trash and cancel their reminders. Commits."""
    now = utcnow()
    for job in jobs:
        job.deleted_at = now
        await reminders.remove_job_reminders(db, job.id)
    await db.commit()
    return len(jobs)


async def list_trash(db: AsyncSession, user: User) -> dict:
    """Everything in the user's trash, newest first, with the date each item will be purged."""
    tasks = await _trashed(db, Task, user.id)
    jobs = await _trashed(db, JobApplication, user.id)
    trashed_ids = {t.id for t in tasks}
    keep = timedelta(days=settings.trash_retention_days)

    def item(kind: str, row, title: str, subtitle: str | None) -> dict:
        deleted = ensure_utc(row.deleted_at)
        return {"kind": kind, "id": row.id, "title": title, "subtitle": subtitle,
                "deleted_at": deleted, "expires_at": deleted + keep}

    items = [
        item("task", t, t.title, "Subtask" if t.parent_id else (t.category.name if t.category else None))
        for t in tasks
        if t.parent_id not in trashed_ids  # shown as part of their parent
    ]
    items += [item("job", j, j.company, j.role) for j in jobs]
    items.sort(key=lambda i: i["deleted_at"], reverse=True)
    return {"items": items, "total": len(items), "retention_days": settings.trash_retention_days}


async def restore(db: AsyncSession, user: User, task_ids: list[uuid.UUID], job_ids: list[uuid.UUID]) -> int:
    """Take items out of the trash and schedule their reminders again. Commits.

    Ids that are not in this user's trash are ignored. Returns the number of items restored.
    """
    from app.services.tasks import log_activity

    tasks = await _trashed(db, Task, user.id, task_ids)
    jobs = await _trashed(db, JobApplication, user.id, job_ids)
    pref = await get_preferences(db, user.id)
    subs = await _subtasks(db, [t.id for t in tasks])
    deleted_at = {t.id: ensure_utc(t.deleted_at) for t in tasks}
    # A subtask deleted on its own, before its parent, stays in the trash.
    with_parent = [s for s in subs if s.deleted_at and ensure_utc(s.deleted_at) == deleted_at[s.parent_id]]
    for t in {t.id: t for t in [*tasks, *with_parent]}.values():
        t.deleted_at = None
        await reminders.sync_task_reminders(db, t, lead_minutes=pref.reminder_lead_minutes, tz_name=user.timezone)
    for t in tasks:
        await log_activity(db, user.id, t.id, t.title, "restored", "Restored from trash.")
    for job in jobs:
        job.deleted_at = None
        await reminders.sync_job_reminders(db, job, lead_minutes=pref.reminder_lead_minutes)
    await db.commit()
    return len(tasks) + len(jobs)


async def _purge(db: AsyncSession, tasks: list[Task], jobs: list[JobApplication]) -> int:
    """Permanently delete rows and their files. Commits."""
    from app.services.tasks import _remove_files

    ids = {t.id for t in tasks}
    tasks = [t for t in tasks if t.parent_id not in ids]  # the database cascades to subtasks
    subs = await _subtasks(db, [t.id for t in tasks])
    files = [a.stored_path for t in [*tasks, *subs] for a in (t.attachments or [])]
    if jobs:
        stmt = select(Attachment.stored_path).where(Attachment.job_application_id.in_([j.id for j in jobs]))
        files += (await db.execute(stmt)).scalars().all()
    for row in [*tasks, *jobs]:
        await db.delete(row)
    await db.commit()
    # Files go last: if the database delete fails, no row is left pointing to a missing file.
    _remove_files(files)
    return len(tasks) + len(jobs)


async def purge(db: AsyncSession, user: User, task_ids: list[uuid.UUID] | None, job_ids: list[uuid.UUID] | None) -> int:
    """Permanently delete the given trashed items. ``None`` means everything of that kind."""
    return await _purge(
        db, await _trashed(db, Task, user.id, task_ids), await _trashed(db, JobApplication, user.id, job_ids)
    )


async def purge_expired(db: AsyncSession, now: datetime | None = None, limit: int = 500) -> int:
    """Permanently delete items of all users that are past the retention time. Commits."""
    cutoff = (ensure_utc(now) or utcnow()) - timedelta(days=settings.trash_retention_days)
    rows = []
    for model in (Task, JobApplication):
        stmt = select(model).where(model.deleted_at < cutoff).limit(limit).execution_options(**INCLUDE_TRASHED)
        rows.append(list((await db.execute(stmt)).scalars().unique().all()))
    return await _purge(db, *rows) if any(rows) else 0
