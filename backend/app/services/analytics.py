"""Analytics & AI summaries — everything is computed from the user's real task data.

Used by the /analytics routes and by the dashboard, which reuses the summary without AI. The numbers are
always counted in Python. The AI model may only rewrite them as text, and there is a rule-based text when
no model answers. Days and hours are in the user's timezone. Subtasks are not counted.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import prompts
from app.agents.schemas import SummaryContent
from app.core.logging import get_logger
from app.core.timeutil import day_bounds_utc, ensure_utc, get_zone, iso, utcnow
from app.llm_providers.base import ProviderChainError
from app.llm_providers.router import router
from app.models.enums import PRIORITY_CODES, PRIORITY_LABELS
from app.models.task import Category, Task
from app.models.user import User

log = get_logger("analytics")


def _local_date(dt: datetime, tz) -> str:
    return ensure_utc(dt).astimezone(tz).date().isoformat()


async def analytics_overview(db: AsyncSession, user: User, *, days: int = 30, now: datetime | None = None) -> dict:
    """All numbers for the analytics page.

    `days` (limited to 7-180) sets the window for the daily chart, the hour chart and average completion time.
    The other totals cover all tasks.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    days = max(7, min(int(days or 30), 180))
    tz = get_zone(user.timezone)
    start_local_date = now.astimezone(tz).date() - timedelta(days=days - 1)
    # Start at local midnight, then convert to UTC because stored times are UTC.
    window_start = datetime.combine(start_local_date, time.min, tzinfo=tz).astimezone(timezone.utc)

    tasks = list(
        (
            await db.execute(
                select(Task).where(Task.user_id == user.id, Task.parent_id.is_(None))
            )
        ).unique().scalars().all()
    )
    cats = list((await db.execute(select(Category).where(Category.user_id == user.id).order_by(Category.sort_order.asc()))).scalars().all())
    cat_by_id = {c.id: c for c in cats}

    active = [t for t in tasks if t.status == "active"]
    completed = [t for t in tasks if t.status == "completed"]
    archived = [t for t in tasks if t.status == "archived"]
    overdue = [t for t in active if t.due_at is not None and ensure_utc(t.due_at) < now]

    # Daily series over the window
    day_keys: list[str] = []
    d = start_local_date
    while d <= now.astimezone(tz).date():
        day_keys.append(d.isoformat())
        d += timedelta(days=1)
    created_by_day: Counter[str] = Counter()
    completed_by_day: Counter[str] = Counter()
    for t in tasks:
        if t.created_at and ensure_utc(t.created_at) >= window_start:
            key = _local_date(t.created_at, tz)
            if key in day_keys:
                created_by_day[key] += 1
        if t.status == "completed" and t.completed_at and ensure_utc(t.completed_at) >= window_start:
            key = _local_date(t.completed_at, tz)
            if key in day_keys:
                completed_by_day[key] += 1
    daily = [
        {"date": k, "completed": completed_by_day.get(k, 0), "created": created_by_day.get(k, 0)}
        for k in day_keys
    ]

    # Category breakdown
    by_category: list[dict] = []
    for c in cats:
        c_active = [t for t in active if t.category_id == c.id]
        c_completed = [t for t in completed if t.category_id == c.id]
        c_overdue = [t for t in overdue if t.category_id == c.id]
        durations = [
            (ensure_utc(t.completed_at) - ensure_utc(t.created_at)).total_seconds() / 3600.0
            for t in c_completed
            if t.completed_at and t.created_at and ensure_utc(t.completed_at) >= window_start
        ]
        total = len(c_active) + len(c_completed)
        by_category.append({
            "id": str(c.id), "name": c.name, "slug": c.slug, "color": c.color,
            "active": len(c_active), "completed": len(c_completed), "overdue": len(c_overdue),
            "total": total,
            "completion_rate": round(len(c_completed) / total, 3) if total else 0.0,
            "avg_completion_hours": round(sum(durations) / len(durations), 1) if durations else None,
        })

    # Priority breakdown
    by_priority: list[dict] = []
    for p in range(4):
        by_priority.append({
            "priority": p, "code": PRIORITY_CODES[p], "label": PRIORITY_LABELS[p],
            "active": sum(1 for t in active if int(t.priority) == p),
            "completed": sum(1 for t in completed if int(t.priority) == p),
        })

    # Completion streaks (local days with >=1 completion)
    comp_dates = sorted({
        ensure_utc(t.completed_at).astimezone(tz).date()
        for t in completed if t.completed_at
    })
    today_local = now.astimezone(tz).date()
    comp_set = set(comp_dates)
    current_streak = 0
    # Nothing done yet today does not break the streak: start counting from yesterday.
    cursor = today_local if today_local in comp_set else (today_local - timedelta(days=1))
    while cursor in comp_set:
        current_streak += 1
        cursor -= timedelta(days=1)
    # Longest run of days in a row, over the whole history.
    longest = 0
    run = 0
    prev = None
    for d in comp_dates:
        if prev is not None and (d - prev).days == 1:
            run += 1
        else:
            run = 1
        longest = max(longest, run)
        prev = d

    # Hour-of-day completion distribution (local)
    by_hour = [0] * 24
    for t in completed:
        if t.completed_at and ensure_utc(t.completed_at) >= window_start:
            by_hour[ensure_utc(t.completed_at).astimezone(tz).hour] += 1

    # Recent pace. `last7` counts from the start of today, and `prev7` counts the seven days before today.
    start7, end7 = day_bounds_utc(user.timezone, now)
    week_ago = start7 - timedelta(days=7)
    last7 = sum(1 for t in completed if t.completed_at and week_ago + timedelta(days=7) <= ensure_utc(t.completed_at) < end7)
    prev7 = sum(1 for t in completed if t.completed_at and week_ago <= ensure_utc(t.completed_at) < week_ago + timedelta(days=7))

    overdue_days = [
        (now - ensure_utc(t.due_at)).total_seconds() / 86400.0 for t in overdue if t.due_at
    ]
    total_closed = len(completed) + len(active)
    # A completed task without a due date counts as on time here. `on_time_with_due_rate` leaves those out.
    on_time = sum(1 for t in completed if t.completed_at and (t.due_at is None or ensure_utc(t.completed_at) <= ensure_utc(t.due_at)))
    with_due_completed = sum(1 for t in completed if t.due_at is not None and t.completed_at)

    return {
        "period": {"days": days, "from": window_start.isoformat(), "to": now.isoformat(), "timezone": user.timezone or "UTC"},
        "totals": {
            "active": len(active),
            "completed": len(completed),
            "archived": len(archived),
            "overdue": len(overdue),
            "completed_in_window": sum(completed_by_day.values()),
            "created_in_window": sum(created_by_day.values()),
            "completion_rate": round(len(completed) / total_closed, 3) if total_closed else 0.0,
            "on_time_rate": round(on_time / len(completed), 3) if completed else None,
            "on_time_with_due_rate": round(sum(1 for t in completed if t.completed_at and t.due_at and ensure_utc(t.completed_at) <= ensure_utc(t.due_at)) / with_due_completed, 3) if with_due_completed else None,
            "current_streak_days": current_streak,
            "longest_streak_days": longest,
            "overdue_avg_days": round(sum(overdue_days) / len(overdue_days), 1) if overdue_days else 0.0,
            "active_without_due": sum(1 for t in active if t.due_at is None),
            "completed_last_7_days": last7,
            "completed_previous_7_days": prev7,
        },
        "daily": daily,
        "by_category": by_category,
        "by_priority": by_priority,
        "by_hour": by_hour,
    }


def _period_bounds(period: str, tz, now: datetime) -> tuple[datetime, datetime, str]:
    """Return (start_utc, end_utc, label). 'day' = today, 'week' = this week (Mon start) incl. today, 'month' = last 30 days."""
    period = (period or "week").lower()
    local_now = now.astimezone(tz)
    if period == "day":
        start_local = datetime.combine(local_now.date(), time.min, tzinfo=tz)
        end_local = start_local + timedelta(days=1)
        return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), "Today"
    if period == "month":
        start_local = datetime.combine(local_now.date() - timedelta(days=29), time.min, tzinfo=tz)
        end_local = datetime.combine(local_now.date() + timedelta(days=1), time.min, tzinfo=tz)
        return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), "Last 30 days"
    monday = local_now.date() - timedelta(days=local_now.weekday())
    start_local = datetime.combine(monday, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=7)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), "This week"


async def summary_facts(db: AsyncSession, user: User, *, period: str = "week", now: datetime | None = None) -> dict:
    """Collect the numbers and task titles that a summary may mention.

    Both the rule-based text and the AI prompt are built only from this dict. Title lists are cut short to keep
    the prompt small.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    tz = get_zone(user.timezone)
    start, end, label = _period_bounds(period, tz, now)
    tasks = list(
        (await db.execute(select(Task).where(Task.user_id == user.id, Task.parent_id.is_(None)))).unique().scalars().all()
    )
    active = [t for t in tasks if t.status == "active"]
    # The period can end in the future (end of this week), so stop at now. The extra second includes a task
    # completed at this very moment.
    completed_in = [t for t in tasks if t.completed_at and start <= ensure_utc(t.completed_at) < min(end, now + timedelta(seconds=1))]
    created_in = [t for t in tasks if start <= ensure_utc(t.created_at) < min(end, now + timedelta(seconds=1))]
    overdue = [t for t in active if t.due_at is not None and ensure_utc(t.due_at) < now]
    start_day, end_day = day_bounds_utc(user.timezone, now)
    due_today = [t for t in active if t.due_at is not None and start_day <= ensure_utc(t.due_at) < end_day]
    high = sorted([t for t in active if int(t.priority) <= 1], key=lambda t: (int(t.priority), -(t.priority_score or 0)))
    top = sorted(active, key=lambda t: (int(t.priority), -(t.priority_score or 0), ensure_utc(t.due_at) or now + timedelta(days=365)))[:5]

    # Compare with the same length of time just before the period. Only the elapsed part is used, so a
    # half-finished week is not compared with a full one.
    span = min(end, now) - start
    prev_start = start - span
    prev_completed = sum(1 for t in tasks if t.completed_at and prev_start <= ensure_utc(t.completed_at) < start)

    by_category: Counter[str] = Counter()
    for t in completed_in:
        by_category[t.category.name if t.category else "Uncategorised"] += 1

    def brief(t: Task) -> dict:
        return {
            "title": t.title,
            "priority_code": PRIORITY_CODES.get(int(t.priority), "P2"),
            "due_at": iso(t.due_at),
            "category": t.category.name if t.category else None,
        }

    return {
        "period": period, "label": label,
        "stats": {
            "completed_in_period": len(completed_in),
            "completed_previous_period": prev_completed,
            "created_in_period": len(created_in),
            "active": len(active),
            "overdue": len(overdue),
            "due_today": len(due_today),
            "high_priority": len(high),
            "completed_total": sum(1 for t in tasks if t.status == "completed"),
            "current_streak_days": 0,
        },
        "completed_titles": [t.title for t in sorted(completed_in, key=lambda t: ensure_utc(t.completed_at) or now, reverse=True)[:12]],
        "completed_by_category": dict(by_category),
        "overdue_titles": [t.title for t in overdue[:8]],
        "due_today_titles": [t.title for t in due_today[:8]],
        "top_open": [brief(t) for t in top],
        "high_priority_open": [brief(t) for t in high[:6]],
    }


def deterministic_summary(facts: dict, user_name: str) -> tuple[str, str]:
    """Write the (title, text) summary with fixed rules, without a model.

    Used by the dashboard on every load, and by ai_summary when AI is off or fails.
    """
    s = facts["stats"]
    label = facts["label"]
    period = facts["period"]
    first = (user_name or "").split(" ")[0] or "there"
    title = {"day": "Today's briefing", "week": "Your week in review", "month": "Your month in review"}.get(period, "Your review")
    parts: list[str] = []
    completed = s["completed_in_period"]
    prev = s["completed_previous_period"]
    if completed:
        trend = ""
        if prev:
            if completed > prev:
                trend = f" — up from {prev} in the previous period"
            elif completed < prev:
                trend = f" — down from {prev} in the previous period"
            else:
                trend = f", matching the previous period ({prev})"
        parts.append(f"{first}, you completed {completed} task{'s' if completed != 1 else ''} {label.lower()}{trend}.")
    else:
        parts.append(f"{first}, no tasks have been completed {label.lower()} yet — the next small win is the best place to start.")
    cat_bits = [f"{k} ({v})" for k, v in sorted(facts.get("completed_by_category", {}).items(), key=lambda kv: -kv[1])[:3]]
    if cat_bits:
        parts.append("Most of that progress came from " + ", ".join(cat_bits) + ".")
    if s["overdue"]:
        parts.append(
            f"{s['overdue']} task{'s are' if s['overdue'] != 1 else ' is'} overdue — clear or deliberately reschedule "
            f"{facts['overdue_titles'][0] if facts.get('overdue_titles') else 'the oldest one'} first."
        )
    if s["due_today"]:
        parts.append(f"{s['due_today']} task{'s are' if s['due_today'] != 1 else ' is'} due today.")
    top = facts.get("top_open") or []
    if top:
        parts.append(f"Suggested focus: {top[0]['title']} ({top[0]['priority_code']}).")
    if s["active"]:
        parts.append(f"{s['active']} task{'s remain' if s['active'] != 1 else ' remains'} open in total.")
    return title, " ".join(parts)


async def ai_summary(db: AsyncSession, user: User, *, period: str = "week", now: datetime | None = None, use_ai: bool = True) -> dict:
    """Summary text for a period, written by the AI model when possible.

    Never fails because of the model: the rule-based text stays in place on any error. `provider` is "rules" in
    that case.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    facts = await summary_facts(db, user, period=period, now=now)
    title, text = deterministic_summary(facts, user.name)
    provider, used_ai, model = "rules", False, None
    if use_ai:
        try:
            res = await router.complete(
                db, user,
                messages=prompts.summary_messages(facts, facts["label"]),
                schema=SummaryContent, task_type="summary", max_tokens=500, temperature=0.4,
            )
            parsed = res.parsed if isinstance(res.parsed, SummaryContent) else SummaryContent.model_validate(res.parsed)
            if parsed.summary.strip():
                title = (parsed.title or title).strip()[:120]
                text = parsed.summary.strip()
                provider, used_ai, model = res.provider, True, res.model
        # No provider is set up or none could answer. This is expected, so keep the rule-based text without a log.
        except ProviderChainError:
            pass
        except Exception as exc:  # noqa: BLE001
            log.warning("summary_llm_failed", error=str(exc)[:200])
    return {
        "period": period,
        "title": title,
        "summary": text,
        "provider": provider,
        "model": model,
        "used_ai": used_ai,
        "stats": facts["stats"],
        "facts": facts,
        "generated_at": now,
    }
