"""Repeating tasks: when the next one is due, and how many were done in a row.

Each occurrence stores the streak as it stood *before* it (``Task.streak_state``), and completing it
hands the updated streak to the next one. So a streak never depends on old completed tasks, which
may have been deleted, and undoing a completion simply falls back to the stored value.

Pure date logic without database access; ``services.tasks`` and ``services.reminders`` call it. A repeat
rule is a dict: ``freq``, ``interval``, and optionally ``days`` (0 = Monday) and ``until``.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta

from app.core.timeutil import ensure_utc, get_zone, utcnow

# Tasks meant for every day: reminded at their time, and moved to today when a day is missed.
DAILY_FREQS = ("daily", "weekdays")
DEFAULT_DAILY_TIME = time(20, 0)


def is_daily(recurrence: dict | None) -> bool:
    return bool(recurrence) and recurrence.get("freq") in DAILY_FREQS


def next_after(base: datetime, recurrence: dict) -> datetime:
    """One step of the schedule. ``base`` must be in the user's timezone so that weekdays are right
    and the clock time stays the same when daylight saving changes."""
    freq = recurrence.get("freq")
    interval = max(1, int(recurrence.get("interval") or 1))
    if freq == "daily":
        return base + timedelta(days=interval)
    if freq == "weekdays":
        nxt = base + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        return nxt
    if freq == "weekly":
        days = sorted({int(d) for d in (recurrence.get("days") or [])})
        if not days:
            return base + timedelta(weeks=interval)
        for step in range(1, 8):
            cand = base + timedelta(days=step)
            if cand.weekday() in days:
                # honour interval > 1 by jumping whole weeks from the found weekday
                if interval > 1:
                    cand = cand + timedelta(weeks=interval - 1)
                return cand
        return base + timedelta(weeks=interval)
    if freq == "monthly":
        month_index = base.month - 1 + interval
        year = base.year + month_index // 12
        month = month_index % 12 + 1
        # Day 31 does not exist in every month: use the last day instead.
        day = min(base.day, calendar.monthrange(year, month)[1])
        return base.replace(year=year, month=month, day=day)
    if freq == "yearly":
        year = base.year + interval
        # 29 February becomes the 28th in a normal year.
        day = min(base.day, calendar.monthrange(year, base.month)[1])
        return base.replace(year=year, day=day)
    return base + timedelta(days=1)


def _until(recurrence: dict) -> datetime | None:
    """End date of the rule, or None if it has none (or it is not readable)."""
    if not recurrence.get("until"):
        return None
    try:
        return ensure_utc(datetime.fromisoformat(str(recurrence["until"]).replace("Z", "+00:00")))
    except ValueError:
        return None


def compute_next_occurrence(
    base_due: datetime | None, recurrence: dict | None, now: datetime, tz_name: str | None = None
) -> datetime | None:
    """First occurrence after ``base_due`` that is still in the future."""
    if not recurrence:
        return None
    now = ensure_utc(now) or utcnow()
    nxt = next_after((ensure_utc(base_due) or now).astimezone(get_zone(tz_name)), recurrence)
    # Skip dates that already passed. The guard stops a bad rule from looping forever.
    guard = 0
    while nxt <= now and guard < 5000:
        nxt = next_after(nxt, recurrence)
        guard += 1
    until = _until(recurrence)
    if until is not None and nxt > until:
        return None
    return ensure_utc(nxt)


def first_daily_due(recurrence: dict, now: datetime, tz_name: str | None) -> datetime:
    """Due time for a daily task created without one; without it there would be nothing to remind about."""
    local = ensure_utc(now).astimezone(get_zone(tz_name))  # type: ignore[union-attr]
    due = datetime.combine(local.date(), DEFAULT_DAILY_TIME, tzinfo=local.tzinfo)
    while due <= local or (recurrence.get("freq") == "weekdays" and due.weekday() >= 5):
        due += timedelta(days=1)
    return ensure_utc(due)  # type: ignore[return-value]


def missed_until(due_at: datetime | None, recurrence: dict | None, now: datetime, tz_name: str | None) -> datetime | None:
    """New due time for a daily task whose day passed without it being done, or None to leave it."""
    due = ensure_utc(due_at)
    if due is None or not is_daily(recurrence):
        return None
    assert recurrence is not None
    zone = get_zone(tz_name)
    today = ensure_utc(now).astimezone(zone).date()  # type: ignore[union-attr]
    current = due.astimezone(zone)
    until = _until(recurrence)
    # Step through the schedule and keep the last occurrence that is not after today.
    moved = None
    for _ in range(5000):
        current = next_after(current, recurrence)
        if current.date() > today or (until is not None and current > until):
            break
        moved = current
    return ensure_utc(moved)


# --- Streaks --------------------------------------------------------------------------

def _local_date(dt: datetime, tz_name: str | None) -> date:
    # A streak counts calendar days as the user sees them, not UTC days.
    return ensure_utc(dt).astimezone(get_zone(tz_name)).date()  # type: ignore[union-attr]


def _broken_from(state: dict, recurrence: dict) -> date:
    """The streak is lost once this date arrives: the occurrence after the next one."""
    # Noon: only the date matters here.
    base = datetime.combine(date.fromisoformat(state["last_due"]), time(12))
    return next_after(next_after(base, recurrence), recurrence).date()


def clean_streak_state(value: object) -> dict | None:
    """Validate a stored or imported streak."""
    if not isinstance(value, dict):
        return None
    try:
        count, best = int(value["count"]), int(value["best"])
        last_due, last_done = date.fromisoformat(value["last_due"]), date.fromisoformat(value["last_done"])
    except (KeyError, TypeError, ValueError):
        return None
    if count < 1:
        return None
    return {"count": count, "best": max(count, best), "last_due": last_due.isoformat(), "last_done": last_done.isoformat()}


def streak_after(
    state: dict | None, recurrence: dict, due_at: datetime | None, completed_at: datetime, tz_name: str | None
) -> dict:
    """The streak once an occurrence is completed."""
    done = _local_date(completed_at, tz_name)
    due = _local_date(due_at, tz_name) if due_at else done
    if state and due < _broken_from(state, recurrence):
        # Finishing several days' tasks in one day counts as one.
        count = state["count"] + (1 if done > date.fromisoformat(state["last_done"]) else 0)
        best = max(state["best"], count)
    else:
        count = 1
        best = max(1, state["best"] if state else 0)
    return {"count": count, "best": best, "last_due": due.isoformat(), "last_done": done.isoformat()}


def streak_view(task, tz_name: str | None, now: datetime | None = None) -> dict | None:
    """``{"current", "best"}`` for a repeating task, else None."""
    if not task.recurrence or task.parent_id is not None:
        return None
    state = task.streak_state
    # A completed task shows the streak including itself; an open one shows the streak before it.
    if task.completed_at is not None:
        state = streak_after(state, task.recurrence, task.due_at, task.completed_at, tz_name)
        return {"current": state["count"], "best": state["best"]}
    if not state:
        return {"current": 0, "best": 0}
    # The stored streak may have ended since: today, or the new due date, is already past the limit.
    limit = _broken_from(state, task.recurrence)
    alive = _local_date(now or utcnow(), tz_name) < limit and (
        task.due_at is None or _local_date(task.due_at, tz_name) < limit
    )
    return {"current": state["count"] if alive else 0, "best": state["best"]}
