"""Task service: create, update, complete, repeat, bulk-edit, list and serialize tasks.

The main write path for tasks. Used by the task API routes, the AI capture pipeline, the trash and
the scheduler. Priority rules live in ``services.priority``, repeat rules in ``services.recurrence``
and reminders in ``services.reminders``; this module combines them.

Sessions are async with autoflush off, so code here flushes before queries that must see new rows.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import INCLUDE_TRASHED
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.timeutil import day_bounds_utc, ensure_utc, get_zone, iso, utcnow
from app.models.enums import PRIORITY_CODES, PRIORITY_LABELS, TASK_SORTS, TASK_VIEWS
from app.models.job import JobApplication
from app.models.task import Category, Tag, Task, TaskActivity, TaskDependency, TaskEmbedding, task_tags
from app.models.user import User, UserPreference
from app.repositories.tasks import TaskFilters, query_tasks
from app.schemas.settings import PreferencesOut
from app.schemas.task import (
    ActivityOut,
    AttachmentOut,
    CategoryOut,
    DependencyRef,
    SubtaskOut,
    TagOut,
    TaskBulkIn,
    TaskCreate,
    TaskListOut,
    TaskOut,
    TaskUpdate,
)
from app.services import priority as priority_engine
from app.services import recurrence as recurring
from app.services import reminders
from app.services import trash
from app.services.auth import get_preferences
from app.services.classification import classify_text, find_category_by_slug
from app.services.links import pick_link
from app.services.priority import PriorityResult, evaluate_priority, priority_label, suggest_due_for


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------

async def log_activity(
    db: AsyncSession,
    user_id: uuid.UUID,
    task_id: uuid.UUID | None,
    task_title: str | None,
    action: str,
    detail: str | None = None,
    meta: dict | None = None,
) -> None:
    """Add an entry to the activity history. Does not commit.

    The title is copied, so the entry still makes sense after the task is permanently deleted.
    """
    db.add(
        TaskActivity(
            user_id=user_id,
            task_id=task_id,
            task_title=(task_title or "")[:300] or None,
            action=action,
            detail=detail,
            meta=meta,
        )
    )


async def _get_categories(db: AsyncSession, user_id: uuid.UUID) -> list[Category]:
    return list(
        (await db.execute(select(Category).where(Category.user_id == user_id).order_by(Category.sort_order.asc()))).scalars().all()
    )


async def get_category_or_404(db: AsyncSession, user_id: uuid.UUID, category_id: uuid.UUID) -> Category:
    """Load a category of this user. Another user's category also gives a 404."""
    cat = (
        await db.execute(select(Category).where(Category.id == category_id, Category.user_id == user_id))
    ).scalar_one_or_none()
    if not cat:
        raise NotFoundError("Category not found.")
    return cat


async def get_task_or_404(db: AsyncSession, user: User, task_id: uuid.UUID) -> Task:
    """Load a task of this user. Another user's task, or one in the trash, also gives a 404."""
    task = (
        await db.execute(select(Task).where(Task.id == task_id, Task.user_id == user.id))
    ).unique().scalar_one_or_none()
    if not task:
        raise NotFoundError("Task not found.")
    return task


async def get_or_create_tags(db: AsyncSession, user_id: uuid.UUID, names: list[str]) -> list[Tag]:
    """Tag rows for these names, ignoring case and duplicates. Missing tags are created (no commit)."""
    result: list[Tag] = []
    for raw in names:
        name = " ".join(str(raw).strip().split())[:32]
        if not name:
            continue
        normalized = name.lower()
        if any(t.normalized == normalized for t in result):
            continue
        tag = (
            await db.execute(select(Tag).where(Tag.user_id == user_id, Tag.normalized == normalized))
        ).scalar_one_or_none()
        if tag is None:
            tag = Tag(user_id=user_id, name=name, normalized=normalized)
            db.add(tag)
            await db.flush()
        result.append(tag)
    return result


async def _next_position(db: AsyncSession, user_id: uuid.UUID, parent_id: uuid.UUID | None) -> int:
    """Next free place at the end of the manual order, counted among tasks with the same parent."""
    stmt = select(func.max(Task.position)).where(Task.user_id == user_id)
    stmt = stmt.where(Task.parent_id == parent_id) if parent_id else stmt.where(Task.parent_id.is_(None))
    current = (await db.execute(stmt)).scalar_one_or_none()
    return int(current) + 1 if current is not None else 0


def normalize_recurrence(value) -> dict | None:
    """Clean a repeat rule from the API or the AI into the dict stored on the task.

    Returns None when there is no rule or the frequency is unknown. ``days`` uses 0 = Monday.
    """
    if value is None:
        return None
    data = value.model_dump() if hasattr(value, "model_dump") else dict(value)
    freq = data.get("freq")
    if freq not in ("daily", "weekdays", "weekly", "monthly", "yearly"):
        return None
    out: dict = {"freq": freq, "interval": max(1, min(365, int(data.get("interval") or 1)))}
    if freq == "weekly":
        days = sorted({int(d) for d in (data.get("days") or []) if 0 <= int(d) <= 6})
        if days:
            out["days"] = days
    until = data.get("until")
    if until:
        out["until"] = iso(until if isinstance(until, datetime) else datetime.fromisoformat(str(until)))
    return out


def _deps_satisfied(status: str | None) -> bool:
    # An archived dependency was never finished, so it still blocks.
    return status in ("completed",)


# --------------------------------------------------------------------------------------
# Serialization
# --------------------------------------------------------------------------------------

async def serialize_tasks(
    db: AsyncSession,
    user_id: uuid.UUID,
    tasks: list[Task],
    *,
    include_activity: bool = False,
    now: datetime | None = None,
) -> list[TaskOut]:
    """Turn tasks into API objects, with subtasks, dependencies, job, streak and (optionally) history.

    Related rows are loaded in one query per kind for the whole list, not one per task.
    """
    if not tasks:
        return []
    now = ensure_utc(now) or utcnow()
    assert now is not None
    ids = [t.id for t in tasks]

    subtasks = (
        await db.execute(
            select(Task).where(Task.parent_id.in_(ids)).order_by(Task.position.asc(), Task.created_at.asc())
        )
    ).scalars().unique().all()
    subs_by_parent: dict[uuid.UUID, list[Task]] = defaultdict(list)
    for sub in subtasks:
        if sub.parent_id:
            subs_by_parent[sub.parent_id].append(sub)

    all_ids = ids + [s.id for s in subtasks]
    # Dependency rows in both directions: what these tasks wait for, and what waits for them.
    dep_rows = (
        await db.execute(
            select(TaskDependency.task_id, TaskDependency.depends_on_task_id).where(
                or_(TaskDependency.task_id.in_(all_ids), TaskDependency.depends_on_task_id.in_(all_ids))
            )
        )
    ).all()
    related_ids = {a for a, _ in dep_rows} | {b for _, b in dep_rows}
    related_map: dict[uuid.UUID, tuple] = {}
    if related_ids:
        for row in (
            await db.execute(select(Task.id, Task.title, Task.status, Task.due_at, Task.priority).where(Task.id.in_(related_ids)))
        ).all():
            related_map[row[0]] = row

    # A related task in the trash is missing from related_map, so it neither shows nor blocks.
    depend_on_map: dict[uuid.UUID, list[DependencyRef]] = defaultdict(list)
    blocks_map: dict[uuid.UUID, list[DependencyRef]] = defaultdict(list)
    for task_id, dep_id in dep_rows:
        rel = related_map.get(dep_id)
        if rel:
            depend_on_map[task_id].append(
                DependencyRef(id=rel[0], title=rel[1], status=rel[2], due_at=ensure_utc(rel[3]), priority=rel[4])
            )
        rel2 = related_map.get(task_id)
        if rel2:
            blocks_map[dep_id].append(
                DependencyRef(id=rel2[0], title=rel2[1], status=rel2[2], due_at=ensure_utc(rel2[3]), priority=rel2[4])
            )

    job_ids = {t.job_application_id for t in tasks if t.job_application_id}
    job_map: dict[uuid.UUID, dict] = {}
    if job_ids:
        for job in (
            await db.execute(
                select(JobApplication.id, JobApplication.company, JobApplication.role, JobApplication.stage).where(
                    JobApplication.id.in_(job_ids), JobApplication.user_id == user_id
                )
            )
        ).all():
            job_map[job[0]] = {"id": str(job[0]), "company": job[1], "role": job[2], "stage": job[3]}

    activity_map: dict[uuid.UUID, list[ActivityOut]] = defaultdict(list)
    if include_activity:
        rows = (
            await db.execute(
                select(TaskActivity).where(TaskActivity.task_id.in_(ids)).order_by(TaskActivity.created_at.desc()).limit(400)
            )
        ).scalars().all()
        # At most 40 entries per task, newest first (and 400 for the whole call).
        for row in rows:
            if len(activity_map[row.task_id]) < 40:  # type: ignore[index]
                activity_map[row.task_id].append(ActivityOut.model_validate(row))  # type: ignore[index]

    # The timezone is only needed to work out streaks, so look it up only for repeating tasks.
    tz_name = None
    if any(t.recurrence for t in tasks):
        tz_name = (await db.execute(select(User.timezone).where(User.id == user_id))).scalar_one_or_none()

    out: list[TaskOut] = []
    for t in tasks:
        due = ensure_utc(t.due_at)
        subs = subs_by_parent.get(t.id, [])
        depends_on = depend_on_map.get(t.id, [])
        blocks_all = blocks_map.get(t.id, [])
        # Finished or archived tasks are no longer held up by this one.
        blocks = [b for b in blocks_all if b.status == "active"]
        p = int(t.priority)
        out.append(
            TaskOut(
                id=t.id,
                title=t.title,
                description=t.description,
                notes=t.notes,
                link=t.link,
                status=t.status,
                priority=p,
                priority_code=PRIORITY_CODES.get(p, "P2"),
                priority_label=PRIORITY_LABELS.get(p, "Medium"),
                priority_source=t.priority_source,
                priority_override=bool(t.priority_override),
                priority_score=t.priority_score,
                priority_explanation=t.priority_explanation,
                priority_factors=t.priority_factors,
                ai_suggested_priority=t.ai_suggested_priority,
                ai_priority_reason=t.ai_priority_reason,
                suggested_due_at=ensure_utc(t.suggested_due_at),
                suggested_due_reason=t.suggested_due_reason,
                due_at=due,
                estimate_minutes=t.estimate_minutes,
                recurrence=t.recurrence,
                streak=recurring.streak_view(t, tz_name, now),
                category=CategoryOut.model_validate(t.category) if t.category else None,
                category_source=t.category_source,
                category_override=bool(t.category_override),
                tags=[TagOut.model_validate(tag) for tag in t.tags],
                parent_id=t.parent_id,
                position=t.position,
                job_application_id=t.job_application_id,
                job_application=job_map.get(t.job_application_id) if t.job_application_id else None,
                recurrence_parent_id=t.recurrence_parent_id,
                source=t.source,
                ai_meta=t.ai_meta,
                completed_at=ensure_utc(t.completed_at),
                archived_at=ensure_utc(t.archived_at),
                created_at=ensure_utc(t.created_at),
                updated_at=ensure_utc(t.updated_at),
                is_overdue=bool(due and t.status == "active" and due < now),
                depends_on=depends_on,
                blocks=blocks,
                blocked=any(not _deps_satisfied(d.status) for d in depends_on),
                subtasks=[
                    SubtaskOut(
                        id=s.id, title=s.title, status=s.status, priority=s.priority,
                        due_at=ensure_utc(s.due_at), position=s.position,
                        created_at=ensure_utc(s.created_at), completed_at=ensure_utc(s.completed_at),
                    )
                    for s in subs
                ],
                subtask_counts={"done": sum(1 for s in subs if s.status == "completed"), "total": len(subs)},
                attachments=[AttachmentOut.model_validate(a) for a in t.attachments],
                activity=activity_map.get(t.id) if include_activity else None,
            )
        )
    return out


async def serialize_task(db: AsyncSession, user_id: uuid.UUID, task: Task, *, include_activity: bool = True, now: datetime | None = None) -> TaskOut:
    return (await serialize_tasks(db, user_id, [task], include_activity=include_activity, now=now))[0]


# --------------------------------------------------------------------------------------
# Priority & classification application
# --------------------------------------------------------------------------------------

def _rule_evaluate(
    task: Task,
    *,
    pref: UserPreference,
    history: dict,
    stats: dict,
    now: datetime,
    tz_name: str,
    job: JobApplication | None,
    tags: list[str] | None = None,
) -> PriorityResult:
    """Run the rule engine on a task's current values. Changes nothing."""
    return evaluate_priority(
        title=task.title,
        description=task.description,
        notes=task.notes,
        due_at=task.due_at,
        estimate_minutes=task.estimate_minutes,
        category=task.category,
        focus_categories=list(pref.focus_categories or []),
        weights=dict(pref.weights or {}),
        blocks_count=stats.get("blocks", 0),
        open_dependencies=stats.get("open_deps", 0),
        tags=list(tags or []),
        job_stage=job.stage if job else None,
        now=now,
        history=history,
    )


async def recompute_priority(
    db: AsyncSession,
    user: User,
    task: Task,
    *,
    pref: UserPreference | None = None,
    history: dict | None = None,
    categories: list[Category] | None = None,
    job: JobApplication | None = None,
    now: datetime | None = None,
    allow_suggestion: bool = True,
) -> None:
    """Update a task's score, priority and explanation. Does not commit.

    Order of precedence: the user's manual choice, then the AI suggestion, then the rule score. The
    rule score is always stored too, so the user can compare. A subtask just copies its parent.
    """
    if task.parent_id is not None:
        parent = await db.get(Task, task.parent_id)
        if parent is not None:
            task.priority = parent.priority
        return
    now = ensure_utc(now) or utcnow()
    assert now is not None
    pref = pref or await get_preferences(db, user.id)
    history = history if history is not None else await priority_engine.compute_history(db, user.id)
    stats = (await priority_engine.dependency_stats(db, user.id, [task.id]))[task.id]
    if job is None and task.job_application_id:
        job = await db.get(JobApplication, task.job_application_id)
    # Always read tag names from the database: never rely on a relationship collection being
    # loaded on a just-flushed instance (implicit lazy IO is illegal under async SQLAlchemy).
    tag_names = list(
        (
            await db.execute(
                select(Tag.name)
                .join(task_tags, task_tags.c.tag_id == Tag.id)
                .where(task_tags.c.task_id == task.id)
            )
        ).scalars().all()
    )
    rule = _rule_evaluate(
        task, pref=pref, history=history, stats=stats, now=now, tz_name=user.timezone, job=job, tags=tag_names
    )

    task.priority_score = rule.score
    task.priority_factors = rule.factors

    # The user chose the priority: keep it, and only refresh the score and the explanation.
    if task.priority_override:
        task.priority_source = "user"
        task.priority_explanation = (
            f"Set manually by you to {priority_label(int(task.priority))}. "
            f"Rule engine scores it {rule.score}/100 ({priority_label(rule.priority)})."
        )
        return

    if task.ai_suggested_priority is not None and 0 <= int(task.ai_suggested_priority) <= 3:
        task.priority = int(task.ai_suggested_priority)
        task.priority_source = "ai"
        ai_reason = (task.ai_priority_reason or "model assessment").strip().rstrip(".")
        task.priority_explanation = (
            f"AI suggested {priority_label(task.priority)}: {ai_reason}. "
            f"Rule score {rule.score}/100 ({priority_label(rule.priority)})."
        )
    else:
        task.priority = rule.priority
        task.priority_source = "rule"
        task.priority_explanation = rule.explanation

    # A suggested deadline only makes sense while there is no real one, and only for P0/P1 tasks.
    if task.due_at is not None:
        task.suggested_due_at = None
        task.suggested_due_reason = None
    elif allow_suggestion and task.suggested_due_at is None and task.priority <= 1:
        suggested, reason = suggest_due_for(task.priority, now, user.timezone)
        task.suggested_due_at = suggested
        task.suggested_due_reason = reason


async def apply_classification(task: Task, categories: list[Category], *, force: bool = False) -> None:
    """Set the category from keywords. Skips subtasks, and tasks whose category the user chose
    (unless ``force``)."""
    if task.parent_id is not None:
        return
    if task.category_override and not force:
        return
    text = " ".join(filter(None, [task.title, task.description, task.notes]))
    result = classify_text(text, categories)
    task.category = result.category
    task.category_id = result.category.id
    task.category_source = "rule"
    task.category_override = False


# --------------------------------------------------------------------------------------
# Dependencies
# --------------------------------------------------------------------------------------

async def _user_dependency_edges(db: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, set[uuid.UUID]]:
    """All "depends on" links of the user, as task id -> ids it depends on."""
    rows = (
        await db.execute(
            select(TaskDependency.task_id, TaskDependency.depends_on_task_id)
            .join(Task, Task.id == TaskDependency.task_id)
            .where(Task.user_id == user_id)
        )
    ).all()
    edges: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for a, b in rows:
        edges[a].add(b)
    return edges


def _would_cycle(edges: dict[uuid.UUID, set[uuid.UUID]], task_id: uuid.UUID, new_dep: uuid.UUID) -> bool:
    # Adding task -> new_dep creates a cycle if task is reachable from new_dep by following "depends on".
    stack = [new_dep]
    seen: set[uuid.UUID] = set()
    while stack:
        cur = stack.pop()
        if cur == task_id:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(edges.get(cur, ()))
    return False


async def set_dependencies(db: AsyncSession, user: User, task: Task, depends_on_ids: list[uuid.UUID]) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Replace the dependencies of a task. Flushes but does not commit. Returns (old ids, new ids).

    Every id must be a task of this user (404 otherwise). A link to itself or one that closes a circle
    is refused, because those tasks could never be unblocked.
    """
    unique_ids = []
    for dep_id in depends_on_ids:
        if dep_id == task.id:
            raise BadRequestError("A task cannot depend on itself.", code="self_dependency")
        if dep_id not in unique_ids:
            unique_ids.append(dep_id)
    dep_tasks: list[Task] = []
    if unique_ids:
        dep_tasks = list(
            (await db.execute(select(Task).where(Task.user_id == user.id, Task.id.in_(unique_ids)))).scalars().all()
        )
        if len(dep_tasks) != len(unique_ids):
            raise NotFoundError("One or more dependency tasks were not found.")
    edges = await _user_dependency_edges(db, user.id)
    old_ids = set(edges.get(task.id, set()))
    new_ids = set(unique_ids)
    # Links being removed can stay in the graph: they start at this task, and the search stops as
    # soon as it reaches this task, so they never change the answer.

    for dep_id in new_ids - old_ids:
        if _would_cycle(edges, task.id, dep_id):
            raise ConflictError("This dependency would create a circular chain.", code="dependency_cycle")
    existing = set(
        (await db.execute(select(TaskDependency.depends_on_task_id).where(TaskDependency.task_id == task.id))).scalars().all()
    )
    for dep_id in existing - new_ids:
        await db.execute(
            delete(TaskDependency).where(TaskDependency.task_id == task.id, TaskDependency.depends_on_task_id == dep_id)
        )
    for dep_id in new_ids - existing:
        db.add(TaskDependency(task_id=task.id, depends_on_task_id=dep_id))
    await db.flush()
    # Both this task and the tasks it depends on (their "blocks" count) can change.
    return old_ids, new_ids


# --------------------------------------------------------------------------------------
# Recurrence
# --------------------------------------------------------------------------------------

async def spawn_next_occurrence(
    db: AsyncSession,
    user: User,
    task: Task,
    *,
    now: datetime | None = None,
    pref: UserPreference | None = None,
    categories: list[Category] | None = None,
    history: dict | None = None,
) -> Task | None:
    """Create the next occurrence of a repeating task that was just completed. Does not commit.

    Returns None when the task does not repeat, the repeat rule has ended, or the next one exists.
    """
    if not task.recurrence or task.parent_id is not None:
        return None
    now = ensure_utc(now) or utcnow()
    assert now is not None
    # Look in the trash too: a next occurrence the user deleted must not come back.
    existing = (
        await db.execute(select(Task).where(Task.recurrence_parent_id == task.id).limit(1).execution_options(**INCLUDE_TRASHED))
    ).scalars().first()
    streak = recurring.streak_after(
        task.streak_state, task.recurrence, task.due_at, ensure_utc(task.completed_at) or now, user.timezone
    )
    # Completed again after being reopened: the next one is already there, only its streak changes.
    if existing is not None:
        if existing.status == "active":
            existing.streak_state = streak
        return None
    next_due = recurring.compute_next_occurrence(task.due_at, task.recurrence, now, user.timezone)
    if next_due is None:
        return None

    # A manual priority is carried over; otherwise the new task is scored again for its new date.
    inherited_priority = task.priority if task.priority_override else None
    child = await insert_task(
        db,
        user,
        title=task.title,
        description=task.description,
        notes=task.notes,
        link=task.link,
        category=task.category,
        category_source=task.category_source if task.category_source == "user" else "rule",
        category_override=task.category_override if task.category_source == "user" else False,
        priority=inherited_priority,
        priority_override=bool(task.priority_override),
        ai_suggested_priority=None if task.priority_override else task.ai_suggested_priority,
        ai_priority_reason=None if task.priority_override else task.ai_priority_reason,
        due_at=next_due,
        estimate_minutes=task.estimate_minutes,
        recurrence=task.recurrence,
        tags=[tg.name for tg in (task.tags or [])],
        job_application_id=task.job_application_id,
        source="recurring",
        recurrence_parent_id=task.id,
        streak_state=streak,
        now=now,
        commit=False,
        pref=pref,
        categories=categories,
        history=history,
        activity_detail=f"Next occurrence created from “{task.title}”.",
    )
    # Subtasks are copied as open, so each occurrence starts with a fresh checklist.
    sub_rows = (await db.execute(select(Task).where(Task.parent_id == task.id).order_by(Task.position.asc()))).scalars().all()
    for sub in sub_rows:
        db.add(
            Task(
                user_id=user.id,
                title=sub.title,
                description=sub.description,
                status="active",
                category_id=child.category_id,
                category_source=child.category_source,
                category_override=child.category_override,
                priority=child.priority,
                priority_source=child.priority_source,
                priority_override=child.priority_override,
                parent_id=child.id,
                position=sub.position,
                source="recurring",
            )
        )
    await db.flush()
    # repair_missing_recurrences() looks for this entry, so keep the action name in sync.
    await log_activity(
        db, user.id, task.id, task.title, "recurrence_spawned",
        f"Next occurrence scheduled for {iso(next_due)}.", {"next_task_id": str(child.id), "next_due_at": iso(next_due)},
    )
    return child


async def _undo_next_occurrence(db: AsyncSession, user: User, task: Task) -> None:
    """A repeating task was reopened: take back the occurrence that completing it created, unless
    something was done with it since. Otherwise the same task would be listed twice."""
    child = (await db.execute(select(Task).where(Task.recurrence_parent_id == task.id).limit(1))).scalars().first()
    if child is None or child.status != "active":
        return
    # Any attachment, any history entry after "created", or any closed subtask means it was used.
    touched = child.attachments or (
        await db.execute(
            select(TaskActivity.id).where(TaskActivity.task_id == child.id, TaskActivity.action != "created").limit(1)
        )
    ).scalar_one_or_none()
    if not touched:
        touched = (
            await db.execute(select(Task.id).where(Task.parent_id == child.id, Task.status != "active").limit(1))
        ).scalar_one_or_none()
    if touched:
        # Keep it, but take back the streak it got from the completion that is now undone.
        child.streak_state = task.streak_state
        return
    await reminders.remove_task_reminders(db, child.id, only_pending=False)
    # Remove its history too: deleting a task only clears task_id on those rows, so they would stay
    # in the recent activity list.
    await db.execute(delete(TaskActivity).where(TaskActivity.task_id == child.id))
    await db.delete(child)
    await db.flush()


async def _skip_missed_days(db: AsyncSession, user: User, task: Task, now: datetime) -> bool:
    """Move a daily task whose day has passed to today, so it is asked for again. The streak ends."""
    if task.status != "active" or task.parent_id is not None:
        return False
    due = recurring.missed_until(task.due_at, task.recurrence, now, user.timezone)
    if due is None:
        return False
    missed = ensure_utc(task.due_at).astimezone(get_zone(user.timezone))  # type: ignore[union-attr]
    task.due_at = due
    # A new day starts with a fresh checklist.
    for sub in (await db.execute(select(Task).where(Task.parent_id == task.id, Task.status == "completed"))).scalars().all():
        sub.status = "active"
        sub.completed_at = None
    await log_activity(db, user.id, task.id, task.title, "missed", f"Not done on {missed:%a %d %b}. Moved to the next day.")
    await db.flush()
    return True


async def roll_missed_daily_tasks(db: AsyncSession, *, now: datetime | None = None, limit: int = 500) -> int:
    """Without this a missed day would leave a daily task overdue, with no reminder ever again. Commits."""
    now = ensure_utc(now) or utcnow()
    late = (
        await db.execute(
            select(Task)
            .where(
                Task.status == "active",
                Task.parent_id.is_(None),
                Task.due_at < now,
                Task.recurrence["freq"].as_string().in_(recurring.DAILY_FREQS),
            )
            .order_by(Task.due_at.asc())
            .limit(limit)
        )
    ).scalars().unique().all()
    moved = 0
    for task in late:
        user = await db.get(User, task.user_id)
        if user is None or not await _skip_missed_days(db, user, task, now):
            continue
        pref = await get_preferences(db, user.id)
        await recompute_priority(db, user, task, pref=pref, now=now)
        await reminders.sync_task_reminders(db, task, lead_minutes=pref.reminder_lead_minutes, now=now, tz_name=user.timezone)
        moved += 1
    if moved:
        await db.commit()
    return moved


async def repair_missing_recurrences(db: AsyncSession, *, now: datetime | None = None, limit: int = 50) -> int:
    """Safety net: create the next occurrence for completed repeating tasks that never got one. Commits.

    Looks at all users, but only at the last 120 days. Run by the scheduler and by a Celery task.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    cutoff = now - timedelta(days=120)
    completed = (
        await db.execute(
            select(Task)
            .where(
                Task.status == "completed",
                Task.parent_id.is_(None),
                Task.recurrence.is_not(None),
                Task.completed_at.is_not(None),
                Task.completed_at >= cutoff,
            )
            .order_by(Task.completed_at.desc())
            .limit(300)
        )
    ).scalars().unique().all()
    spawned = 0
    for task in completed:
        # Checking the log, not the child itself: the user may have deleted that occurrence.
        already_spawned = (
            await db.execute(
                select(TaskActivity.id)
                .where(TaskActivity.task_id == task.id, TaskActivity.action == "recurrence_spawned")
                .limit(1)
            )
        ).scalar_one_or_none()
        if already_spawned:
            continue
        user = await db.get(User, task.user_id)
        if not user:
            continue
        try:
            new_task = await spawn_next_occurrence(db, user, task, now=now)
            if new_task is not None:
                spawned += 1
                if spawned >= limit:
                    break
        except Exception:  # noqa: BLE001
            await db.rollback()
    if spawned or db.new:
        await db.commit()
    return spawned


# --------------------------------------------------------------------------------------
# Insert / create / update
# --------------------------------------------------------------------------------------

async def insert_task(
    db: AsyncSession,
    user: User,
    *,
    title: str,
    description: str | None = None,
    notes: str | None = None,
    link: str | None = None,
    category: Category | None = None,
    category_source: str | None = None,
    category_override: bool = False,
    priority: int | None = None,
    priority_override: bool = False,
    ai_suggested_priority: int | None = None,
    ai_priority_reason: str | None = None,
    due_at: datetime | None = None,
    suggested_due_at: datetime | None = None,
    suggested_due_reason: str | None = None,
    estimate_minutes: int | None = None,
    recurrence: dict | None = None,
    tags: list[str] | None = None,
    parent_id: uuid.UUID | None = None,
    depends_on: list[uuid.UUID] | None = None,
    job_application_id: uuid.UUID | None = None,
    source: str = "manual",
    ai_meta: dict | None = None,
    recurrence_parent_id: uuid.UUID | None = None,
    streak_state: dict | None = None,
    now: datetime | None = None,
    commit: bool = True,
    pref: UserPreference | None = None,
    categories: list[Category] | None = None,
    history: dict | None = None,
    activity_detail: str | None = None,
    position: int | None = None,
) -> Task:
    """Create one task or subtask with its category, tags, dependencies, priority and reminders.

    Shared by manual creation, AI capture, repeating tasks and duplicates. Pass ``commit=False`` to
    create several tasks in one transaction, and ``pref``/``categories``/``history`` to avoid loading
    them again for each task. A subtask takes category, priority and job from its parent.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    pref = pref or await get_preferences(db, user.id)
    categories = categories or await _get_categories(db, user.id)
    title = " ".join(title.split())[:300]
    if not title:
        raise BadRequestError("Task title is required.")

    parent: Task | None = None
    if parent_id is not None:
        parent = await get_task_or_404(db, user, parent_id)
        if parent.parent_id is not None:
            raise BadRequestError("Subtasks can only be one level deep.")
        if parent.status == "archived":
            raise BadRequestError("Cannot add a subtask to an archived task.")

    if job_application_id is not None:
        job = await db.get(JobApplication, job_application_id)
        if job is None or job.user_id != user.id:
            raise NotFoundError("Job application not found.")

    # Category resolution
    if parent is not None:
        category = parent.category
        category_source = parent.category_source
        category_override = parent.category_override
    elif category is None:
        # A throwaway task, never added to the session, just to run the classifier on the text.
        probe = Task(title=title, description=description, notes=notes, category_override=category_override)
        await apply_classification(probe, categories)
        category = probe.category
        category_source = "rule"
    else:
        category_source = category_source or "rule"

    recurrence_data = normalize_recurrence(recurrence)
    # A daily task without a time gets a default one, otherwise it would never send a reminder.
    if parent is None and due_at is None and recurring.is_daily(recurrence_data):
        due_at = recurring.first_daily_due(recurrence_data, now, user.timezone)  # type: ignore[arg-type]

    # Without a given priority this starts at 2 (Medium); recompute_priority() below sets the real one.
    task = Task(
        user_id=user.id,
        title=title,
        description=(description or None),
        notes=(notes or None),
        link=link,
        status="active",
        category_id=category.id if category else None,
        category=category,
        category_source=category_source or "rule",
        category_override=bool(category_override) if parent is None else bool(parent.category_override),
        priority=int(priority if priority is not None else (parent.priority if parent is not None and priority is None else 2)),
        priority_override=bool(priority_override),
        ai_suggested_priority=ai_suggested_priority if parent is None else None,
        ai_priority_reason=ai_priority_reason if parent is None else None,
        suggested_due_at=ensure_utc(suggested_due_at) if parent is None else None,
        suggested_due_reason=suggested_due_reason if parent is None else None,
        due_at=ensure_utc(due_at),
        estimate_minutes=estimate_minutes,
        recurrence=recurrence_data,
        parent_id=parent_id,
        position=position if position is not None else await _next_position(db, user.id, parent_id),
        job_application_id=job_application_id if parent is None else parent.job_application_id,
        recurrence_parent_id=recurrence_parent_id,
        streak_state=streak_state,
        source=source,
        ai_meta=ai_meta,
    )
    if parent is not None:
        task.priority = parent.priority
        task.priority_source = parent.priority_source
        task.priority_override = parent.priority_override
    db.add(task)
    await db.flush()
    # After a flush, relationship collections are not guaranteed to be "loaded" for a freshly
    # inserted instance in async SQLAlchemy. Load them explicitly so rule evaluation and
    # serialization never trigger implicit lazy IO (MissingGreenlet).
    await db.refresh(task, attribute_names=["tags", "category", "attachments"])

    if tags:
        task.tags = await get_or_create_tags(db, user.id, tags)

    if depends_on:
        old_ids, new_ids = await set_dependencies(db, user, task, depends_on)
        # The AI pipeline reads this to re-score the tasks that now block others.
        task._fresh_deps = new_ids  # type: ignore[attr-defined]

    # Flush tag links and dependency rows so the first priority evaluation sees them
    # (sessions run with autoflush=False, so aggregate queries would otherwise miss them).
    if tags or depends_on:
        await db.flush()

    if parent is None:
        await recompute_priority(db, user, task, pref=pref, history=history, categories=categories, now=now)
        await reminders.sync_task_reminders(db, task, lead_minutes=pref.reminder_lead_minutes, now=now, tz_name=user.timezone)

    label = {
        "nl": "Created from natural language",
        "ai": "Created by AI assistant",
        "recurring": "Recurring occurrence created",
    }.get(source, "Task created")
    await log_activity(db, user.id, task.id, task.title, "created", activity_detail or label, {"source": source})
    await db.flush()

    if commit:
        await db.commit()
        await db.refresh(task)
    return task


async def create_task(db: AsyncSession, user: User, data: TaskCreate) -> Task:
    """Create a task from the "new task" form. Commits.

    A category or priority the user picked is marked as an override, so the rules never change it.
    """
    category = None
    cat_override = False
    if data.category_id is not None:
        category = await get_category_or_404(db, user.id, data.category_id)
        cat_override = True
    priority_override = data.priority is not None
    dep_ids = [d for d in data.depends_on if d]
    recurrence = normalize_recurrence(data.recurrence)
    return await insert_task(
        db,
        user,
        title=data.title,
        description=data.description,
        # Keep the text as first written: the summary feature works from it and replaces the description.
        ai_meta={"original_text": data.description} if data.description else None,
        notes=data.notes,
        link=data.link or pick_link(data.description),
        category=category,
        category_source="user" if category else None,
        category_override=cat_override,
        priority=data.priority,
        priority_override=priority_override,
        due_at=data.due_at,
        estimate_minutes=data.estimate_minutes,
        recurrence=recurrence,
        tags=list(data.tags or []),
        parent_id=data.parent_id,
        depends_on=dep_ids,
        job_application_id=data.job_application_id,
        source="manual",
    )


async def update_task(db: AsyncSession, user: User, task: Task, data: TaskUpdate) -> Task:
    """Apply an edit to a task. Commits.

    Only fields present in the request are touched (``model_fields_set``), so sending null clears an
    optional field while leaving it out keeps it.
    """
    fields = data.model_fields_set
    now = utcnow()
    assert now is not None
    pref = await get_preferences(db, user.id)
    categories = await _get_categories(db, user.id)
    history: dict | None = None
    changes: list[str] = []
    resync_reminders = False

    if task.status == "archived" and fields - {"title", "description", "notes"}:
        # allow edits, status restored explicitly elsewhere
        pass

    if "title" in fields and data.title is not None and data.title != task.title:
        task.title = data.title
        changes.append("title")
    if "description" in fields:
        new_desc = data.description if data.description else None
        if new_desc != task.description:
            # First description this task gets: remember it as the original text for the summary feature.
            if new_desc and not task.description and not (task.ai_meta or {}).get("original_text"):
                task.ai_meta = {**(task.ai_meta or {}), "original_text": new_desc}
            task.description = new_desc
            changes.append("description")
    if "notes" in fields:
        new_notes = data.notes if data.notes else None
        if new_notes != task.notes:
            task.notes = new_notes
            changes.append("notes")

    if "link" in fields and data.link != task.link:
        task.link = data.link
        changes.append("link")

    if "category_id" in fields:
        # Clearing the category means "Other". It still counts as the user's choice.
        if data.category_id is None:
            new_cat = find_category_by_slug(categories, "other") or (categories[0] if categories else None)
        else:
            new_cat = await get_category_or_404(db, user.id, data.category_id)
        if new_cat is not None:
            old_id = task.category_id
            task.category = new_cat
            task.category_id = new_cat.id
            task.category_source = "user"
            task.category_override = True
            if old_id != new_cat.id:
                changes.append(f"category → {new_cat.name}")

    if "priority" in fields and data.priority is not None:
        # Picking the priority it already has also counts: it pins the value.
        if int(data.priority) != task.priority or not task.priority_override:
            task.priority = int(data.priority)
            task.priority_override = True
            task.priority_source = "user"
            changes.append(f"priority → {priority_label(task.priority)} (manual override)")

    if "due_at" in fields:
        new_due = ensure_utc(data.due_at)
        old_due = ensure_utc(task.due_at)
        if new_due != old_due:
            task.due_at = new_due
            if new_due is not None:
                task.suggested_due_at = None
                task.suggested_due_reason = None
            changes.append("due date" if new_due is not None else "removed due date")
            resync_reminders = True

    if "estimate_minutes" in fields:
        if data.estimate_minutes != task.estimate_minutes:
            task.estimate_minutes = data.estimate_minutes
            changes.append("estimate")

    if "recurrence" in fields:
        rec = normalize_recurrence(data.recurrence)
        if rec != task.recurrence:
            task.recurrence = rec
            changes.append("recurrence")
            resync_reminders = True
            if task.due_at is None and task.parent_id is None and recurring.is_daily(rec):
                task.due_at = recurring.first_daily_due(rec, now, user.timezone)  # type: ignore[arg-type]
                changes.append("due date")

    if "tags" in fields and data.tags is not None:
        tag_objs = await get_or_create_tags(db, user.id, data.tags)
        # Load the collection explicitly first: assigning to an unloaded relationship on a
        # persistent instance would trigger a lazy load (illegal IO in async SQLAlchemy).
        await db.refresh(task, attribute_names=["tags"])
        task.tags = tag_objs
        changes.append("tags")

    if "depends_on" in fields and data.depends_on is not None:
        old_ids, new_ids = await set_dependencies(db, user, task, data.depends_on)
        changes.append("dependencies")
        if old_ids != new_ids:
            # Recompute the dependencies whose "blocks" count may have changed.
            for other_id in (old_ids | new_ids):
                other = await db.get(Task, other_id)
                if other is not None and not other.priority_override:
                    await recompute_priority(db, user, other, pref=pref, categories=categories, now=now)

    await db.flush()

    # Re-classify when the text changed and the user has not pinned a category.
    if ("title" in fields or "description" in fields or "notes" in fields) and not task.category_override:
        await apply_classification(task, categories)

    if changes or "category_id" in fields or "priority" in fields:
        await recompute_priority(db, user, task, pref=pref, history=history, categories=categories, now=now)

    if resync_reminders or "category_id" in fields or "priority" in fields or "title" in fields:
        await reminders.sync_task_reminders(db, task, lead_minutes=pref.reminder_lead_minutes, now=now, tz_name=user.timezone)

    if changes:
        await log_activity(db, user.id, task.id, task.title, "updated", ", ".join(changes)[:500])
    await db.commit()
    await db.refresh(task)
    return task


async def reset_priority_override(db: AsyncSession, user: User, task: Task) -> Task:
    """Drop the manual priority and go back to the AI or rule priority. Commits."""
    task.priority_override = False
    await db.flush()
    await recompute_priority(db, user, task)
    await log_activity(db, user.id, task.id, task.title, "priority_reset", "Manual override cleared; priority recomputed.")
    await reminders.sync_task_reminders(db, task, lead_minutes=(await get_preferences(db, user.id)).reminder_lead_minutes, tz_name=user.timezone)
    await db.commit()
    await db.refresh(task)
    return task


async def accept_suggested_due(db: AsyncSession, user: User, task: Task) -> Task:
    """Make the suggested deadline the real one, then update priority and reminders. Commits."""
    if task.suggested_due_at is None:
        raise BadRequestError("This task has no suggested deadline.")
    now = utcnow()
    accepted = ensure_utc(task.suggested_due_at)
    task.due_at = accepted
    task.suggested_due_at = None
    task.suggested_due_reason = None
    await db.flush()
    await recompute_priority(db, user, task, now=now)
    pref = await get_preferences(db, user.id)
    await reminders.sync_task_reminders(db, task, lead_minutes=pref.reminder_lead_minutes, now=now, tz_name=user.timezone)
    await log_activity(db, user.id, task.id, task.title, "due_accepted", f"Accepted suggested deadline ({iso(accepted)}).")
    await db.commit()
    await db.refresh(task)
    return task


async def dismiss_suggested_due(db: AsyncSession, user: User, task: Task) -> Task:
    task.suggested_due_at = None
    task.suggested_due_reason = None
    await log_activity(db, user.id, task.id, task.title, "due_dismissed", "Dismissed suggested deadline.")
    await db.commit()
    await db.refresh(task)
    return task


# --------------------------------------------------------------------------------------
# Status transitions
# --------------------------------------------------------------------------------------

async def _transition_status(db: AsyncSession, user: User, task: Task, target: str, *, now: datetime, pref: UserPreference, categories: list[Category], history: dict) -> bool:
    """Change the status with its side effects (history, reminders, next occurrence). Does not commit.

    target: completed | active (restore) | archived | unarchive. "active" always reopens the task;
    "unarchive" puts it back to what it was before archiving. Returns True if changed.
    """
    if target == "completed":
        if task.status == "completed":
            return False
        # Must run while the task is still active: a late daily task is moved to today first, so that
        # completing it counts for today.
        await _skip_missed_days(db, user, task, now)
        task.status = "completed"
        task.completed_at = now
        task.archived_at = None
        await reminders.remove_task_reminders(db, task.id)
        await db.flush()
        await log_activity(db, user.id, task.id, task.title, "completed", "Marked as done.")
        if task.recurrence and task.parent_id is None:
            await spawn_next_occurrence(db, user, task, now=now, pref=pref, categories=categories, history=history)
        return True

    if target == "active":
        if task.status == "active":
            return False
        previous = task.status
        task.status = "active"
        task.completed_at = None
        task.archived_at = None
        await db.flush()
        if previous == "completed" and task.recurrence and task.parent_id is None:
            await _undo_next_occurrence(db, user, task)
        await log_activity(db, user.id, task.id, task.title, "restored", "Restored to active tasks." if previous == "completed" else "Unarchived to active tasks.")
        await recompute_priority(db, user, task, pref=pref, categories=categories, history=history, now=now)
        await reminders.sync_task_reminders(db, task, lead_minutes=pref.reminder_lead_minutes, now=now, tz_name=user.timezone)
        return True

    if target == "archived":
        if task.status == "archived":
            return False
        task.status = "archived"
        task.archived_at = now
        await reminders.remove_task_reminders(db, task.id)
        await log_activity(db, user.id, task.id, task.title, "archived", "Moved to archive.")
        return True

    if target == "unarchive":
        if task.status != "archived":
            return False
        task.archived_at = None
        # completed_at is kept while archived, so it tells whether the task was finished before.
        if task.completed_at is not None:
            task.status = "completed"
            await log_activity(db, user.id, task.id, task.title, "unarchived", "Returned to finished tasks.")
        else:
            task.status = "active"
            await db.flush()
            await log_activity(db, user.id, task.id, task.title, "unarchived", "Unarchived to active tasks.")
            await recompute_priority(db, user, task, pref=pref, categories=categories, history=history, now=now)
            await reminders.sync_task_reminders(db, task, lead_minutes=pref.reminder_lead_minutes, now=now, tz_name=user.timezone)
        return True
    return False


async def transition_task(db: AsyncSession, user: User, task: Task, target: str, *, now: datetime | None = None) -> Task:
    """Change the status of one task, see _transition_status(). Commits."""
    now = ensure_utc(now) or utcnow()
    assert now is not None
    pref = await get_preferences(db, user.id)
    categories = await _get_categories(db, user.id)
    history = await priority_engine.compute_history(db, user.id)
    await _transition_status(db, user, task, target, now=now, pref=pref, categories=categories, history=history)
    await db.commit()
    await db.refresh(task)
    return task


async def complete_task(db, user, task) -> Task:
    return await transition_task(db, user, task, "completed")


async def restore_task(db, user, task) -> Task:
    return await transition_task(db, user, task, "active")


async def archive_task(db, user, task) -> Task:
    return await transition_task(db, user, task, "archived")


async def unarchive_task(db, user, task) -> Task:
    return await transition_task(db, user, task, "unarchive")


# --------------------------------------------------------------------------------------
# Duplicate / delete
# --------------------------------------------------------------------------------------

def _remove_files(stored_paths: list[str]) -> None:
    """Delete uploaded files from disk. Best effort: a missing or locked file is ignored."""
    root = settings.upload_path
    for rel in stored_paths:
        try:
            # Only delete inside the upload folder, whatever path is stored.
            p = (root / rel).resolve()
            if str(p).startswith(str(root)) and p.is_file():
                p.unlink()
        except Exception:  # noqa: BLE001
            pass


async def delete_task(db: AsyncSession, user: User, task: Task) -> None:
    # Soft delete: the task can be restored until the trash expires.
    await trash.trash_tasks(db, user, [task], "Moved to trash.")


async def duplicate_task(db: AsyncSession, user: User, task: Task) -> Task:
    """Copy a task and its subtasks as a new open task. Commits once at the end.

    Attachments and dependencies are not copied.
    """
    subs = (await db.execute(select(Task).where(Task.parent_id == task.id).order_by(Task.position.asc()))).scalars().all()
    new_title = f"{task.title} (copy)"[:300]
    clone = await insert_task(
        db,
        user,
        title=new_title,
        description=task.description,
        notes=task.notes,
        link=task.link,
        category=task.category,
        category_source=task.category_source,
        category_override=task.category_override,
        priority=task.priority if task.priority_override else None,
        priority_override=bool(task.priority_override),
        ai_suggested_priority=task.ai_suggested_priority,
        ai_priority_reason=task.ai_priority_reason,
        due_at=task.due_at,
        estimate_minutes=task.estimate_minutes,
        recurrence=task.recurrence,
        tags=[tg.name for tg in task.tags],
        job_application_id=task.job_application_id,
        source="manual",
        ai_meta={"duplicated_from": str(task.id)},
        commit=False,
        activity_detail=f"Duplicated from “{task.title}”.",
    )
    for sub in subs:
        await insert_task(
            db, user, title=sub.title, description=sub.description, parent_id=clone.id,
            due_at=sub.due_at, estimate_minutes=sub.estimate_minutes, source="manual", commit=False,
        )
    await db.commit()
    await db.refresh(clone)
    return clone


# --------------------------------------------------------------------------------------
# Listing / queries
# --------------------------------------------------------------------------------------

def _parse_priorities(priority: str | None) -> list[int]:
    """Parse a filter like "0,1" into priorities. Invalid parts are ignored."""
    if not priority:
        return []
    out: list[int] = []
    for part in priority.split(","):
        part = part.strip()
        if part.isdigit() and 0 <= int(part) <= 3:
            out.append(int(part))
    return out


async def list_tasks(
    db: AsyncSession,
    user: User,
    *,
    view: str = "all",
    status: str | None = None,
    category_id: uuid.UUID | None = None,
    category: str | None = None,
    priority: str | None = None,
    tag: str | None = None,
    search: str | None = None,
    sort: str | None = None,
    limit: int = 200,
    offset: int = 0,
    tz: str | None = None,
    include_activity: bool = False,
) -> TaskListOut:
    """List top-level tasks for a view with filters, ready for the API. Unknown view or sort is a 400."""
    if view not in TASK_VIEWS:
        raise BadRequestError(f"Unknown view '{view}'.")
    if sort and sort not in TASK_SORTS:
        raise BadRequestError(f"Unknown sort '{sort}'.")
    filters = TaskFilters(
        view=view,
        status=status,
        category_id=category_id,
        category_slug=category,
        priorities=_parse_priorities(priority),
        tag=tag,
        search=search,
        sort=sort,
        limit=limit,
        offset=offset,
        tz=tz or user.timezone or "UTC",
    )
    rows, total = await query_tasks(db, user.id, filters, utcnow())
    items = await serialize_tasks(db, user.id, rows, include_activity=include_activity)
    return TaskListOut(items=items, total=total)


# --------------------------------------------------------------------------------------
# Bulk operations & reorder
# --------------------------------------------------------------------------------------

async def bulk_action(
    db: AsyncSession,
    user: User,
    data: TaskBulkIn,
    *,
    priority: int | None = None,
    category_id: uuid.UUID | None = None,
    due_at: datetime | None = None,
    tz: str | None = None,
) -> int:
    """Apply one action to many tasks and commit once. Returns how many were affected.

    Ids that do not exist or belong to another user are silently skipped.
    """
    now = utcnow()
    assert now is not None
    pref = await get_preferences(db, user.id)
    categories = await _get_categories(db, user.id)
    history = await priority_engine.compute_history(db, user.id)
    tasks = list(
        (await db.execute(select(Task).where(Task.user_id == user.id, Task.id.in_(data.ids)))).scalars().unique().all()
    )
    if not tasks:
        return 0
    affected = 0
    action = data.action

    if action == "delete":
        return await trash.trash_tasks(db, user, tasks, "Moved to trash (bulk).")

    if action in {"complete", "restore", "archive", "unarchive"}:
        target = {"complete": "completed", "restore": "active", "archive": "archived", "unarchive": "unarchive"}[action]
        for t in tasks:
            if await _transition_status(db, user, t, target, now=now, pref=pref, categories=categories, history=history):
                affected += 1
            if action == "complete":
                # Subtasks of a completed parent may remain open; that's intentional.
                pass
        await db.commit()
        return affected

    if action == "priority":
        if priority is None or not (0 <= int(priority) <= 3):
            raise BadRequestError("A priority between 0 and 3 is required.")
        for t in tasks:
            # A subtask always has the priority of its parent.
            if t.parent_id is not None:
                continue
            t.priority = int(priority)
            t.priority_override = True
            t.priority_source = "user"
            await db.flush()
            await recompute_priority(db, user, t, pref=pref, history=history, categories=categories, now=now)
            await reminders.sync_task_reminders(db, t, lead_minutes=pref.reminder_lead_minutes, now=now, tz_name=user.timezone)
            await log_activity(db, user.id, t.id, t.title, "updated", f"priority → {priority_label(t.priority)} (bulk, manual override)")
            affected += 1
        await db.commit()
        return affected

    if action == "category":
        new_cat = (
            await get_category_or_404(db, user.id, category_id) if category_id is not None
            else (find_category_by_slug(categories, "other") or (categories[0] if categories else None))
        )
        if new_cat is None:
            raise BadRequestError("No category available.")
        for t in tasks:
            t.category = new_cat
            t.category_id = new_cat.id
            t.category_source = "user"
            t.category_override = True
            await db.flush()
            await recompute_priority(db, user, t, pref=pref, history=history, categories=categories, now=now)
            await log_activity(db, user.id, t.id, t.title, "updated", f"category → {new_cat.name} (bulk)")
            affected += 1
        await db.commit()
        return affected

    if action in {"due", "today", "tomorrow"}:
        target_due: datetime | None
        if action == "due":
            target_due = ensure_utc(due_at)
            if target_due is None:
                raise BadRequestError("due_at is required for this bulk action.")
        else:
            tzinfo = get_zone(tz or user.timezone)
            local_now = now.astimezone(tzinfo)
            day = local_now.date() if action == "today" else local_now.date() + timedelta(days=1)
            # "Today" and "tomorrow" mean 18:00 in the user's timezone.
            target_due = datetime.combine(day, dtime(18, 0), tzinfo=tzinfo).astimezone(timezone.utc)
        for t in tasks:
            t.due_at = target_due
            t.suggested_due_at = None
            t.suggested_due_reason = None
            await db.flush()
            await recompute_priority(db, user, t, pref=pref, history=history, categories=categories, now=now)
            await reminders.sync_task_reminders(db, t, lead_minutes=pref.reminder_lead_minutes, now=now, tz_name=user.timezone)
            await log_activity(db, user.id, t.id, t.title, "updated", "due date changed (bulk)")
            affected += 1
        await db.commit()
        return affected

    raise BadRequestError("Unsupported bulk action.")


async def reorder_tasks(db: AsyncSession, user: User, ids: list[uuid.UUID]) -> int:
    """Save a new manual order. Commits.

    The given tasks share out the positions they already hold, so when the list was filtered, the
    tasks that were not on screen keep their place.
    """
    if not ids:
        return 0
    tasks = list(
        (await db.execute(select(Task).where(Task.user_id == user.id, Task.id.in_(ids)))).scalars().all()
    )
    by_id = {t.id: t for t in tasks}
    ordered = [by_id[i] for i in ids if i in by_id]
    if not ordered:
        return 0
    slots = sorted(t.position for t in ordered)
    for task, slot in zip(ordered, slots):
        task.position = slot
    await db.commit()
    return len(ordered)


async def clear_completed(db: AsyncSession, user: User) -> int:
    """Move every completed top-level task to the trash (bulk 'Clear finished')."""
    tasks = list(
        (await db.execute(select(Task).where(Task.user_id == user.id, Task.status == "completed", Task.parent_id.is_(None)))).scalars().unique().all()
    )
    return await trash.trash_tasks(db, user, tasks, "Cleared from finished tasks.")
