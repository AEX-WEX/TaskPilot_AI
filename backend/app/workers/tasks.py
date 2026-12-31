"""Background tasks executed by Celery workers (fresh event loop + engine per task).

Each Celery task at the bottom is a small sync wrapper around an async function above it. Imports of
models and services sit inside the functions, so they only load when a task runs.
"""
from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.logging import get_logger, configure_logging
from app.core.timeutil import utcnow
from app.workers.celery_app import celery_app

log = get_logger("workers.tasks")


def _run(coro):
    """Run ``coro(db)`` to the end with its own event loop and database engine. Celery tasks are sync, and
    async database connections cannot be shared between event loops.
    """
    configure_logging()

    async def runner():
        engine = create_async_engine(settings.database_url, poolclass=NullPool)
        Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
        try:
            async with Session() as db:
                return await coro(db)
        finally:
            await engine.dispose()

    return asyncio.run(runner())


async def _embed_task(db: AsyncSession, task_id: str) -> bool:
    """Refresh the search vector of one task. False when it is gone or did not change."""
    from app.models.task import Task
    from app.services.embeddings import index_task

    task = await db.get(Task, uuid.UUID(task_id))
    if task is None:
        return False
    return await index_task(db, task, commit=True)


async def _reindex(db: AsyncSession) -> int:
    """Refresh the search vectors of up to 2000 tasks and return how many changed."""
    from app.models.task import Task
    from app.models.user import User
    from app.services.embeddings import index_task

    tasks = list((await db.execute(select(Task).limit(2000))).unique().scalars().all())
    done = 0
    for t in tasks:
        owner = await db.get(User, t.user_id)
        if owner is None:
            continue
        try:
            # Unchanged tasks are skipped quickly, by comparing a hash of their text.
            if await index_task(db, t, commit=False):
                done += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("reindex_task_failed", task_id=str(t.id), error=str(exc)[:200])
            await db.rollback()
        # Save in batches, so a crash does not lose all the work.
        if done and done % 50 == 0:
            await db.commit()
    await db.commit()
    return done


async def _repair_recurrences(db: AsyncSession) -> int:
    """Create the next occurrence for finished repeating tasks that have none. The scheduler does this too."""
    from app.services.tasks import repair_missing_recurrences

    count = await repair_missing_recurrences(db)
    await db.commit()
    return count


async def _cleanup_usage(db: AsyncSession) -> int:
    """Delete AI usage logs and read notifications older than 120 days. Unread ones are kept."""
    from datetime import timedelta

    from app.models.ai import AIUsageLog
    from app.models.productivity import Notification

    cutoff = utcnow() - timedelta(days=120)
    n1 = (await db.execute(delete(AIUsageLog).where(AIUsageLog.created_at < cutoff))).rowcount or 0
    n2 = (await db.execute(delete(Notification).where(Notification.created_at < cutoff, Notification.read_at.is_not(None)))).rowcount or 0
    await db.commit()
    return int(n1 + n2)


# Tries again up to two more times, 20 seconds apart, when it fails.
@celery_app.task(name="taskpilot.embed_task", bind=True, max_retries=2, default_retry_delay=20)
def embed_task(self, task_id: str) -> bool:
    try:
        return bool(_run(lambda db: _embed_task(db, task_id)))
    except Exception as exc:  # noqa: BLE001
        raise self.retry(exc=exc)


@celery_app.task(name="taskpilot.reindex_embeddings")
def reindex_embeddings() -> int:
    return int(_run(_reindex))


@celery_app.task(name="taskpilot.repair_recurrences")
def repair_recurrences() -> int:
    return int(_run(_repair_recurrences))


@celery_app.task(name="taskpilot.cleanup_usage")
def cleanup_usage() -> int:
    return int(_run(_cleanup_usage))
