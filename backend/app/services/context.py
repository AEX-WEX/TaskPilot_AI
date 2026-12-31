"""Database-grounded context snapshots for the assistant.

Everything the LLM sees about the user's data comes from these functions, scoped to the
authenticated user. Nothing here calls a chat model.

build_context runs in the graph's context_retrieval step. The rule-based answers in app/agents/answers.py
and the prompts both read its result.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import day_bounds_utc, ensure_utc, get_zone, iso, utcnow
from app.models.enums import PRIORITY_CODES
from app.models.job import JobApplication
from app.models.task import Category, Task
from app.models.user import User
from app.services.auth import get_preferences
from app.services.embeddings import semantic_search


def _task_brief(task: Task, tz_name: str, now: datetime) -> dict:
    """Small JSON-safe view of a task. Notes and description are only flags here, to keep the prompt short."""
    due = ensure_utc(task.due_at)
    local_due = None
    if due is not None:
        local_due = due.astimezone(get_zone(tz_name)).strftime("%Y-%m-%d %H:%M")
    return {
        "id": str(task.id),
        "title": task.title,
        "status": task.status,
        "priority": int(task.priority),
        "priority_code": PRIORITY_CODES.get(int(task.priority), "P2"),
        "priority_source": task.priority_source,
        "priority_score": task.priority_score,
        "priority_override": bool(task.priority_override),
        "due_at": iso(due),
        "due_local": local_due,
        "is_overdue": bool(due and task.status == "active" and due < now),
        "category": task.category.name if task.category else None,
        "category_slug": task.category.slug if task.category else None,
        "estimate_minutes": task.estimate_minutes,
        "tags": [t.name for t in (task.tags or [])],
        "suggested_due_at": iso(task.suggested_due_at),
        "has_notes": bool(task.notes),
        "has_description": bool(task.description),
    }


async def build_context(
    db: AsyncSession,
    user: User,
    *,
    now: datetime | None = None,
    query: str | None = None,
    include_apps: bool = True,
    max_per_bucket: int = 8,
    only_task_ids: list[str] | None = None,
) -> dict:
    """Build a compact, deterministic snapshot of the user's task data.

    With ``only_task_ids`` every list and count covers just those tasks.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    tz_name = user.timezone or "UTC"
    start, end = day_bounds_utc(tz_name, now)
    prefs = await get_preferences(db, user.id)

    stmt = select(Task).where(Task.user_id == user.id, Task.parent_id.is_(None))
    if only_task_ids:
        stmt = stmt.where(Task.id.in_([uuid.UUID(i) for i in only_task_ids]))
        # The user picked these tasks by hand, so show all of them.
        max_per_bucket = len(only_task_ids)
    rows = list(
        (await db.execute(stmt.order_by(Task.position.asc(), Task.created_at.asc()).limit(1500))).unique().scalars().all()
    )
    active = [t for t in rows if t.status == "active"]
    overdue = [t for t in active if t.due_at is not None and ensure_utc(t.due_at) < now]
    due_today = [t for t in active if t.due_at is not None and start <= ensure_utc(t.due_at) < end]
    upcoming = [t for t in active if t.due_at is not None and ensure_utc(t.due_at) >= end]
    inbox = [t for t in active if t.due_at is None]
    # P0 and P1, most important first. Tasks without a due date go last inside each priority.
    high = sorted([t for t in active if int(t.priority) <= 1], key=lambda t: (int(t.priority), ensure_utc(t.due_at) or datetime.max.replace(tzinfo=timezone.utc)))
    top_ranked = sorted(
        active,
        key=lambda t: (int(t.priority), -(int(t.priority_score or 0)), ensure_utc(t.due_at) or datetime.max.replace(tzinfo=timezone.utc)),
    )
    completed = [t for t in rows if t.status == "completed"]
    completed_today = [t for t in completed if t.completed_at and start <= ensure_utc(t.completed_at) < end]
    week_start = now - timedelta(days=7)
    completed_week = [t for t in completed if t.completed_at and ensure_utc(t.completed_at) >= week_start]
    recent_completed = sorted(completed, key=lambda t: ensure_utc(t.completed_at) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)[:6]

    cats = list((await db.execute(select(Category).where(Category.user_id == user.id).order_by(Category.sort_order.asc()))).scalars().all())
    cat_counts: dict[uuid.UUID, int] = {}
    for t in active:
        if t.category_id:
            cat_counts[t.category_id] = cat_counts.get(t.category_id, 0) + 1

    local = now.astimezone(get_zone(tz_name))
    context: dict = {
        "now_utc": now.isoformat(),
        "now_local": local.strftime("%A, %d %B %Y, %H:%M"),
        "timezone": tz_name,
        "user_name": user.name,
        # Counts cover all matching tasks, while the lists below are cut to max_per_bucket.
        "counts": {
            "active": len(active),
            "overdue": len(overdue),
            "due_today": len(due_today),
            "upcoming": len(upcoming),
            "inbox_no_due": len(inbox),
            "high_priority_p0_p1": len(high),
            "completed_today": len(completed_today),
            "completed_last_7_days": len(completed_week),
            "completed_total": len(completed),
        },
        "focus_categories": list(prefs.focus_categories or []),
        "categories": [{"slug": c.slug, "name": c.name, "active": cat_counts.get(c.id, 0)} for c in cats],
        "tasks": {
            "overdue": [_task_brief(t, tz_name, now) for t in overdue[:max_per_bucket]],
            "due_today": [_task_brief(t, tz_name, now) for t in due_today[:max_per_bucket]],
            "high_priority": [_task_brief(t, tz_name, now) for t in high[:max_per_bucket]],
            "top_ranked": [_task_brief(t, tz_name, now) for t in top_ranked[:max(10, max_per_bucket)]],
            "upcoming": [_task_brief(t, tz_name, now) for t in upcoming[:max_per_bucket]],
            "inbox": [_task_brief(t, tz_name, now) for t in inbox[:max_per_bucket]],
            "recently_completed": [_task_brief(t, tz_name, now) for t in recent_completed[:5]],
            "with_suggested_due": [
                _task_brief(t, tz_name, now) for t in active if t.suggested_due_at is not None and t.due_at is None
            ][:max_per_bucket],
        },
    }
    if only_task_ids:
        # First in the dict so it survives when the prompt is cut to length.
        context = {
            "selection_note": "The user selected these tasks. Words like 'these' or 'them' mean this selection, and every list and count below covers only it.",
            "selected_tasks": [_task_brief(t, tz_name, now) for t in rows],
            **context,
        }
    elif query:
        # Tasks that look related to the user's question.
        context["search_matches"] = await semantic_search(db, user.id, query, limit=6)
    if include_apps:
        apps = list(
            (
                await db.execute(
                    select(JobApplication).where(JobApplication.user_id == user.id).order_by(JobApplication.updated_at.desc()).limit(15)
                )
            ).scalars().all()
        )
        context["job_applications"] = [
            {
                "id": str(a.id), "company": a.company, "role": a.role, "stage": a.stage,
                "recruiter_name": a.recruiter_name, "recruiter_email": a.recruiter_email,
                "follow_up_at": iso(a.follow_up_at), "interview_at": iso(a.interview_at),
            }
            for a in apps
        ]
    return context


# ---------------------------------------------------------------------------
# Deterministic answer formatting
# ---------------------------------------------------------------------------

def _fmt_due(value: str | None) -> str:
    if not value:
        return "no due date"
    return value[:16].replace("T", " ")


def fmt_task_brief(b: dict) -> str:
    bits = [f"{b['title']} ({b['priority_code']}"]
    if b.get("due_local"):
        bits[-1] += f", due {b['due_local']}"
    elif b.get("is_overdue"):
        bits[-1] += ", overdue"
    bits[-1] += ")"
    return "".join(bits)


def format_task_list(tasks: list[dict], *, empty: str) -> str:
    """Numbered Markdown list of task briefs for a chat reply, or `empty` when there are none."""
    if not tasks:
        return empty
    lines = []
    for i, t in enumerate(tasks, 1):
        suffix = ""
        if t.get("status") == "completed":
            suffix = " — done"
        elif t.get("due_local"):
            suffix = f" — due {t['due_local']}" + (" (overdue)" if t.get("is_overdue") else "")
        lines.append(f"{i}. **{t['title']}** ({t['priority_code']}{suffix})")
    return "\n".join(lines)


def build_query_context(context: dict) -> str:
    """Short textual block prepended to deterministic answers."""
    c = context["counts"]
    return (
        f"{c['active']} active · {c['overdue']} overdue · {c['due_today']} due today · {c['high_priority_p0_p1']} high priority"
    )
