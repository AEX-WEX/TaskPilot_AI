"""Database engine, session factory and the global "hide trashed rows" filter.

API routes get a session from ``get_db``; the background workers open ``SessionLocal`` themselves.
Key rule: ORM queries never return rows in the trash unless they pass ``INCLUDE_TRASHED``.
"""
from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from app.core.config import settings
from app.models.base import TrashMixin

# Pass as execution options to also see rows that are in the trash.
INCLUDE_TRASHED = {"include_trashed": True}

engine = create_async_engine(
    settings.database_url,
    # Test a pooled connection before use, so a database restart does not break the next request.
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    echo=False,
)

# expire_on_commit=False: objects stay readable after a commit. Otherwise reading an attribute would
# trigger a hidden database call, which fails in async code.
# autoflush=False: queries do not write pending changes first, so code must flush or commit itself.
SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)


@event.listens_for(Session, "do_orm_execute")
def _hide_trashed(state: ORMExecuteState) -> None:
    """Leave trashed rows out of every ORM SELECT unless the query opts in.

    Refreshing an object and loading its relationships are not filtered, so an object
    that is already in hand keeps working after it is moved to the trash.
    """
    if (
        state.is_select
        and not state.is_column_load
        and not state.is_relationship_load
        and not state.execution_options.get("include_trashed", False)
    ):
        state.statement = state.statement.options(
            with_loader_criteria(TrashMixin, lambda cls: cls.deleted_at.is_(None), include_aliases=True)
        )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: one session per request, rolled back when the route raises.

    It does not commit. The services commit their own changes.
    """
    async with SessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
