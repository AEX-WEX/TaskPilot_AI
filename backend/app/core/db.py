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
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    echo=False,
)

SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)


@event.listens_for(Session, "do_orm_execute")
def _hide_trashed(state: ORMExecuteState) -> None:
    """Leave trashed rows out of every ORM SELECT unless the query opts in."""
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
    async with SessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
