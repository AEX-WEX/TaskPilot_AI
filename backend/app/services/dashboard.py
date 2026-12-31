"""Dashboard aggregation: Today's Runway, priorities, progress and the Copilot Brief.

Everything the dashboard page needs in one response, for ``api/routes/insights.py``. Read-only and
without AI calls, so the page loads fast even when no model is available.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import day_bounds_utc, ensure_utc, get_zone, iso, utcnow
from app.models.task import Category, Task, TaskActivity
from app.models.user import User
from app.services import tasks as task_service
from app.services.analytics import deterministic_summary, summary_facts
from app.services.auth import get_preferences
from app.services.context import build_context


def _local_time(t: Task, tz) -> str | None:
    due = ensure_utc(t.due_at)
    return due.astimezone(tz).strftime("%H:%M") if due else None


async def dashboard_overview(db: AsyncSession, user: User, *, now: datetime | None = None) -> dict:
    """Build the dashboard data. "Today" is the user's local day, not the UTC day."""
    now = ensure_utc(now) or utcnow()
    assert now is not None
    tz_name = user.timezone or "UTC"
    tz = get_zone(tz_name)
    start, end = day_bounds_utc(tz_name, now)
    pref = await get_preferences(db, user.id)

    # Load the tasks once and sort them into groups in Python, instead of one query per group.
    rows = list(
        (
            await db.execute(
                select(Task)
                .where(Task.user_id == user.id, Task.parent_id.is_(None))
                .order_by(Task.position.asc(), Task.created_at.asc())
                .limit(1500)
            )
        ).unique().scalars().all()
    )
    active = [t for t in rows if t.status == "active"]
    overdue = sorted([t for t in active if t.due_at is not None and ensure_utc(t.due_at) < now], key=lambda t: ensure_utc(t.due_at) or now)
    due_today = sorted(
        [t for t in active if t.due_at is not None and start <= ensure_utc(t.due_at) < end],
        key=lambda t: ensure_utc(t.due_at) or now,
    )
    upcoming = sorted(
        [t for t in active if t.due_at is not None and ensure_utc(t.due_at) >= end],
        key=lambda t: ensure_utc(t.due_at) or now,
    )
    inbox = sorted([t for t in active if t.due_at is None], key=lambda t: (int(t.priority), -(int(t.priority_score or 0))))
    high = sorted(
        [t for t in active if int(t.priority) <= 1],
        key=lambda t: (int(t.priority), -(int(t.priority_score or 0)), ensure_utc(t.due_at) or datetime.max.replace(tzinfo=timezone.utc)),
    )
    top_ranked = sorted(
        active,
        key=lambda t: (int(t.priority), -(int(t.priority_score or 0)), ensure_utc(t.due_at) or datetime.max.replace(tzinfo=timezone.utc)),
    )
    completed = [t for t in rows if t.status == "completed"]
    completed_today = sorted(
        [t for t in completed if t.completed_at and start <= ensure_utc(t.completed_at) < end],
        key=lambda t: ensure_utc(t.completed_at) or now,
        reverse=True,
    )
    with_suggestions = [t for t in active if t.suggested_due_at is not None and t.due_at is None]

    # Serialize the slices we return.
    # A task that was due earlier today is in both lists; show it once, as overdue.
    open_today = overdue + [t for t in due_today if ensure_utc(t.due_at) >= now]
    runway_tasks = open_today[:30]
    # Serialize each task once, even when it is in several groups. dump() leaves out tasks that are
    # not in this selection.
    wanted: list[Task] = []
    for t in [*runway_tasks, *high[:8], *inbox[:6], *upcoming[:8], *completed_today[:8], *with_suggestions[:6]]:
        if t not in wanted:
            wanted.append(t)
    serialized = await task_service.serialize_tasks(db, user.id, wanted, now=now)
    by_id = {str(s.id): s.model_dump(mode="json") for s in serialized}

    def dump(items: list[Task]) -> list[dict]:
        return [by_id[str(t.id)] for t in items if str(t.id) in by_id]

    runway = []
    for t in runway_tasks:
        s = by_id.get(str(t.id))
        if not s:
            continue
        runway.append({
            **s,
            "time_label": _local_time(t, tz) or "Anytime",
            "overdue": bool(t.due_at is not None and ensure_utc(t.due_at) < now),
        })

    # Latest history entries across all tasks.
    activity_rows = list(
        (
            await db.execute(
                select(TaskActivity).where(TaskActivity.user_id == user.id).order_by(TaskActivity.created_at.desc()).limit(16)
            )
        ).scalars().all()
    )
    recent_activity = [
        {
            "id": str(a.id), "task_id": str(a.task_id) if a.task_id else None, "task_title": a.task_title,
            "action": a.action, "detail": a.detail, "created_at": iso(a.created_at),
        }
        for a in activity_rows
    ]

    # Open and finished counts per category.
    cats = list((await db.execute(select(Category).where(Category.user_id == user.id).order_by(Category.sort_order.asc()))).scalars().all())
    active_by_cat: dict = {}
    done_by_cat: dict = {}
    for t in active:
        active_by_cat[t.category_id] = active_by_cat.get(t.category_id, 0) + 1
    for t in completed:
        done_by_cat[t.category_id] = done_by_cat.get(t.category_id, 0) + 1
    categories = [
        {
            "id": str(c.id), "name": c.name, "slug": c.slug, "color": c.color,
            "active": active_by_cat.get(c.id, 0), "completed": done_by_cat.get(c.id, 0),
        }
        for c in cats
    ]

    # Copilot Brief — deterministic, built from real numbers (no model call on page load).
    facts = await summary_facts(db, user, period="day", now=now)
    title, summary = deterministic_summary(facts, user.name)
    first = (user.name or "").split(" ")[0] or "there"
    # The headline names the most pressing thing: overdue, then due today, then high priority.
    if overdue:
        headline = f"{first}, {len(overdue)} task{'s need' if len(overdue) != 1 else ' needs'} attention first."
        tone = "urgent"
    elif due_today:
        headline = f"{first}, you have {len(due_today)} task{'s' if len(due_today) != 1 else ''} on today's runway."
        tone = "focus"
    elif high:
        headline = f"{first}, nothing is due today — {high[0].title} is your highest-leverage next step."
        tone = "focus"
    else:
        headline = f"{first}, your runway is clear. A good moment to plan ahead."
        tone = "clear"

    brief_bullets: list[str] = []
    if overdue:
        brief_bullets.append(f"{len(overdue)} overdue — oldest: “{overdue[0].title}”.")
    if due_today:
        brief_bullets.append(
            f"{len(due_today)} due today, estimated {sum(int(t.estimate_minutes or 0) for t in due_today)} min of work."
        )
    if high:
        brief_bullets.append(f"{len(high)} high-priority (P0–P1) task{'s' if len(high) != 1 else ''} open.")
    if with_suggestions:
        brief_bullets.append(
            f"{len(with_suggestions)} task{'s have' if len(with_suggestions) != 1 else ' has'} a suggested deadline waiting for your confirmation."
        )
    elif inbox:
        brief_bullets.append(f"{len(inbox)} task{'s' if len(inbox) != 1 else ''} in your inbox without a date.")
    if completed_today:
        brief_bullets.append(f"{len(completed_today)} finished today — nice momentum.")
    if not brief_bullets:
        brief_bullets.append("No open tasks. Capture something with the quick-add bar or ask the copilot.")

    focus_minutes_today = sum(int(t.estimate_minutes or 0) for t in open_today)
    counts = {
        "active": len(active),
        "overdue": len(overdue),
        "due_today": len(due_today),
        "upcoming": len(upcoming),
        "inbox": len(inbox),
        "high_priority": len(high),
        "completed_today": len(completed_today),
        "completed_total": len(completed),
        "suggested_due": len(with_suggestions),
        "focus_minutes_today": focus_minutes_today,
    }
    return {
        "generated_at": now,
        "timezone": tz_name,
        "greeting": f"Good {'morning' if now.astimezone(tz).hour < 12 else ('afternoon' if now.astimezone(tz).hour < 18 else 'evening')}",
        "counts": counts,
        "runway": runway,
        "today": dump(due_today[:20]),
        "overdue": dump(overdue[:20]),
        "high_priority": dump(high[:10]),
        "inbox": dump(inbox[:8]),
        "upcoming": dump(upcoming[:8]),
        "completed_today": dump(completed_today[:10]),
        "suggested_due": dump(with_suggestions[:8]),
        "top_ranked": dump(top_ranked[:8]),
        "recent_activity": recent_activity,
        "categories": categories,
        "copilot_brief": {
            "headline": headline,
            "summary": summary,
            "title": title,
            "bullets": brief_bullets,
            "tone": tone,
            "provider": "rules",
            "used_ai": False,
        },
    }
