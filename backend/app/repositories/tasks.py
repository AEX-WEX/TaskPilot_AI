"""Task query repository: turns list filters into SQL and returns (tasks, total).

Used by ``services.tasks.list_tasks``, which checks the input first and serializes the result.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import day_bounds_utc
from app.models.task import Category, Tag, Task


# All filters for one task list. They are combined with AND, on top of the view's own conditions.
# ``tz`` decides where "today" starts and ends.
@dataclass
class TaskFilters:
    view: str | None = "all"
    status: str | None = None
    category_id: uuid.UUID | None = None
    category_slug: str | None = None
    priorities: list[int] = field(default_factory=list)
    tag: str | None = None
    search: str | None = None
    sort: str | None = None
    due_from: datetime | None = None
    due_to: datetime | None = None
    limit: int = 200
    offset: int = 0
    tz: str = "UTC"


def _apply_view(stmt: Select, view: str | None, now: datetime, start: datetime, end: datetime) -> Select:
    """Limit the query to one of the app's task views. ``end`` is the end of the user's day in UTC."""
    view = view or "all"
    if view == "inbox":
        return stmt.where(Task.status == "active", Task.due_at.is_(None))
    if view == "today":
        # Today includes anything due today plus overdue items — the full "needs attention" list.
        return stmt.where(Task.status == "active", Task.due_at.is_not(None), Task.due_at < end)
    if view == "upcoming":
        return stmt.where(Task.status == "active", Task.due_at.is_not(None), Task.due_at >= end)
    if view == "high_priority":
        return stmt.where(Task.status == "active", Task.priority <= 1)
    if view == "finished":
        return stmt.where(Task.status == "completed")
    if view == "archived":
        return stmt.where(Task.status == "archived")
    # "all" means all open tasks, not finished or archived ones.
    return stmt.where(Task.status == "active")


def _apply_sort(stmt: Select, view: str | None, sort: str | None) -> Select:
    """Order the query. Without an explicit sort, each view has its own default."""
    default_sort = {
        "today": "due",
        "upcoming": "due",
        "high_priority": "priority",
        "finished": "completed",
        "archived": "manual",
    }.get(view or "all", "manual")
    sort = sort or default_sort
    if sort == "due":
        return stmt.order_by(Task.due_at.asc().nulls_last(), Task.priority.asc(), Task.created_at.desc())
    if sort == "priority":
        return stmt.order_by(Task.priority.asc(), Task.due_at.asc().nulls_last(), Task.created_at.desc())
    if sort == "created":
        return stmt.order_by(Task.created_at.desc())
    if sort == "title":
        return stmt.order_by(func.lower(Task.title).asc())
    if sort == "completed":
        return stmt.order_by(Task.completed_at.desc().nulls_last(), Task.created_at.desc())
    return stmt.order_by(Task.position.asc(), Task.created_at.asc())


def _escape_like(value: str) -> str:
    """Escape the LIKE wildcards, so that searching for "50%" finds that text."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def query_tasks(db: AsyncSession, user_id: uuid.UUID, f: TaskFilters, now: datetime) -> tuple[list[Task], int]:
    """One page of a user's top-level tasks, plus the total number of matches for paging.

    Subtasks are never listed by themselves; they are loaded with their parent when serialized.
    """
    start, end = day_bounds_utc(f.tz, now)
    base = select(Task).where(Task.user_id == user_id, Task.parent_id.is_(None), Task.deleted_at.is_(None))
    base = _apply_view(base, f.view, now, start, end)

    if f.status:
        base = base.where(Task.status == f.status)
    if f.category_id:
        base = base.where(Task.category_id == f.category_id)
    if f.category_slug and f.category_slug != "all":
        if f.category_slug == "uncategorized":
            base = base.where(Task.category_id.is_(None))
        else:
            base = base.where(Task.category.has(Category.slug == f.category_slug))
    if f.priorities:
        base = base.where(Task.priority.in_(f.priorities))
    if f.tag:
        base = base.where(Task.tags.any(Tag.normalized == f.tag.strip().lower()))
    if f.search:
        pattern = f"%{_escape_like(f.search.strip())}%"
        base = base.where(
            or_(
                Task.title.ilike(pattern, escape="\\"),
                Task.description.ilike(pattern, escape="\\"),
                Task.notes.ilike(pattern, escape="\\"),
            )
        )
    if f.due_from:
        base = base.where(Task.due_at.is_not(None), Task.due_at >= f.due_from)
    if f.due_to:
        base = base.where(Task.due_at.is_not(None), Task.due_at < f.due_to)

    # Count before applying the limit.
    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one())
    limit = max(1, min(int(f.limit or 200), 500))
    offset = max(0, int(f.offset or 0))
    stmt = _apply_sort(base, f.view, f.sort).limit(limit).offset(offset)
    tasks = list((await db.execute(stmt)).scalars().unique().all())
    return tasks, total
