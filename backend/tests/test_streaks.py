"""Daily tasks: they remind every day, survive missed days and count a streak.

Most tests pass their own ``now`` to the services, so days go by without waiting. Times are in India time,
not UTC, because a "day" must be the user's day and not the server's.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.agents.deterministic import extract_tasks_deterministic
from app.core.db import SessionLocal
from app.core.timeutil import get_zone, utcnow
from app.models.productivity import Notification
from app.models.task import Category, Task
from app.models.user import User
from app.services import recurrence as recurring
from app.services import tasks as task_service
from app.services.reminders import run_scheduler_tick
from tests.conftest import API

IST = "Asia/Kolkata"
DAILY = {"freq": "daily", "interval": 1}


def ist(day: int, hour: int, minute: int = 0) -> datetime:
    """A moment in January 2031 (the 1st is a Wednesday), India time."""
    return datetime(2031, 1, day, hour, minute, tzinfo=get_zone(IST)).astimezone(timezone.utc)


async def _daily(client, title="Learn DSA", due=None, recurrence=DAILY) -> uuid.UUID:
    """Create a repeating task due at 8 pm on 1 January and move its owner to India time. Returns the id."""
    body = {"title": title, "recurrence": recurrence, "due_at": (due or ist(1, 20)).isoformat()}
    res = await client.post(f"{API}/tasks", json=body)
    assert res.status_code == 201, res.text
    async with SessionLocal() as db:
        task = await db.get(Task, uuid.UUID(res.json()["id"]))
        await db.execute(update(User).where(User.id == task.user_id).values(timezone=IST))
        await db.commit()
    return uuid.UUID(res.json()["id"])


async def _open(db, title="Learn DSA") -> list[Task]:
    """Open occurrences with this title, read again from the database."""
    stmt = select(Task).where(Task.title == title, Task.status == "active", Task.parent_id.is_(None))
    return list((await db.execute(stmt.execution_options(populate_existing=True))).scalars().unique().all())


async def _do(db, now: datetime, title="Learn DSA") -> dict:
    """Complete the open occurrence and return its streak."""
    [task] = await _open(db, title)
    user = await db.get(User, task.user_id)
    await task_service.transition_task(db, user, task, "completed", now=now)
    return (await task_service.serialize_task(db, user.id, task, now=now)).streak


async def _current(db, now: datetime, title="Learn DSA") -> dict:
    """The streak shown on the open occurrence at ``now``."""
    [task] = await _open(db, title)
    return (await task_service.serialize_task(db, task.user_id, task, now=now)).streak


async def _notes(db) -> list[tuple[str, str]]:
    """Title and text of the "Learn DSA" notifications, oldest first."""
    rows = (await db.execute(select(Notification).where(Notification.entity_type == "task").order_by(Notification.created_at))).scalars().all()
    return [(n.title, n.body) for n in rows if "Learn DSA" in n.title]


async def test_streak_grows_daily_and_ends_on_a_missed_day(client, user):
    await _daily(client, "Streak A")
    async with SessionLocal() as db:
        assert await _current(db, ist(1, 9), "Streak A") == {"current": 0, "best": 0}
        for day in (1, 2, 3):
            assert (await _do(db, ist(day, 19), "Streak A"))["current"] == day
        assert await _current(db, ist(4, 23), "Streak A") == {"current": 3, "best": 3}
        # The 4th is missed: on the 5th the streak is gone, the best is kept and today's is open.
        assert (await _current(db, ist(5, 0, 1), "Streak A"))["current"] == 0
        assert await task_service.roll_missed_daily_tasks(db, now=ist(5, 0, 1)) >= 1
        [task] = await _open(db, "Streak A")
        assert task.due_at.replace(tzinfo=timezone.utc) == ist(5, 20)
        assert await _do(db, ist(5, 21), "Streak A") == {"current": 1, "best": 3}
        assert await _current(db, ist(6, 8), "Streak A") == {"current": 1, "best": 3}


async def test_finishing_several_days_at_once_counts_once(client, user):
    await _daily(client, "Streak B")
    async with SessionLocal() as db:
        # Each completion opens the next day's task, so all four are finished on the same day.
        for _ in range(4):
            streak = await _do(db, ist(1, 12), "Streak B")
        assert streak["current"] == 1


async def test_reopening_takes_back_the_next_occurrence(client, user):
    first = await _daily(client, "Streak C")
    async with SessionLocal() as db:
        await _do(db, ist(1, 19), "Streak C")
        task = await db.get(Task, first)
        owner = await db.get(User, task.user_id)
        await task_service.transition_task(db, owner, task, "active", now=ist(1, 19, 1))
        assert [t.id for t in await _open(db, "Streak C")] == [first]
        assert (await _current(db, ist(1, 19, 1), "Streak C"))["current"] == 0
        assert (await _do(db, ist(1, 19, 2), "Streak C"))["current"] == 1
        # An occurrence the user already changed is theirs to keep.
        [nxt] = await _open(db, "Streak C")
        await task_service.log_activity(db, owner.id, nxt.id, nxt.title, "updated", "notes")
        await db.commit()
        task = await db.get(Task, first)
        await task_service.transition_task(db, owner, task, "active", now=ist(1, 19, 3))
        assert len(await _open(db, "Streak C")) == 2


async def test_reminds_every_day_even_after_missed_ones(client, user):
    await _daily(client)
    async with SessionLocal() as db:
        await run_scheduler_tick(db, now=ist(1, 19, 30))
        assert await _notes(db) == []  # not an hour early: it is a time to do it, not a deadline
        for day in (1, 2, 3):
            # Each day: just after midnight, at the due time, again a minute later, and two hours later.
            for hour, minute in ((0, 5), (20, 1), (20, 2), (22, 1)):
                await run_scheduler_tick(db, now=ist(day, hour, minute))
        titles = [t for t, _ in await _notes(db)]
        assert titles == ["Time for: Learn DSA", "Still to do: Learn DSA"] * 3
        await _do(db, ist(3, 22, 30))
        await run_scheduler_tick(db, now=ist(4, 20, 1))
        assert (await _notes(db))[-1] == ("Time for: Learn DSA", "Do it today to keep your streak of 1.")
        # Computer off for days: one reminder for today, not one per missed day.
        await run_scheduler_tick(db, now=ist(9, 20, 30))
        await run_scheduler_tick(db, now=ist(9, 20, 31))
        assert len(await _notes(db)) == 8


async def test_daily_without_a_time_gets_one(client, user):
    made = (await client.post(f"{API}/tasks", json={"title": "Read", "recurrence": DAILY})).json()
    assert made["due_at"] and made["streak"] == {"current": 0, "best": 0}
    plain = (await client.post(f"{API}/tasks", json={"title": "Walk"})).json()
    assert plain["due_at"] is None and plain["streak"] is None
    plain = (await client.patch(f"{API}/tasks/{plain['id']}", json={"recurrence": DAILY})).json()
    assert plain["due_at"]


def test_schedule_uses_the_users_own_weekdays_and_clock():
    # 01:00 Monday in India is still Sunday in UTC.
    friday = ist(3, 1)
    assert recurring.compute_next_occurrence(friday, {"freq": "weekdays"}, friday, IST) == ist(6, 1)
    # New York moves its clocks on 9 March 2031; 8 pm stays 8 pm.
    ny = get_zone("America/New_York")
    due = datetime(2031, 3, 8, 20, tzinfo=ny)
    assert recurring.compute_next_occurrence(due, DAILY, due, "America/New_York").astimezone(ny).hour == 20


# A weekly task may be done some days late; leaving out a whole week ends the streak.
def test_weekly_streak_allows_late_but_not_skipped():
    weekly = {"freq": "weekly", "interval": 1}
    one = recurring.streak_after(None, weekly, ist(1, 9), ist(3, 9), IST)
    two = recurring.streak_after(one, weekly, ist(8, 9), ist(12, 9), IST)
    assert two["count"] == 2
    assert recurring.streak_after(two, weekly, ist(22, 9), ist(22, 9), IST)["count"] == 1


# Common ways to write it, including the misspelling "everday".
@pytest.mark.parametrize("text", [
    "Learn DSA every day at 8pm", "remind me to learn DSA everyday at 8 pm", "learn DSA everday at 8pm", "remind me every day to learn DSA at 8pm",
])
async def test_rules_understand_everyday_wording(client, user, text):
    async with SessionLocal() as db:
        cats = list((await db.execute(select(Category))).scalars().all())
    [draft] = extract_tasks_deterministic(text, now=ist(1, 9), tz_name=IST, categories=cats)
    assert draft["title"] == "Learn DSA" and draft["recurrence"] == DAILY
    assert draft["due_at"] == ist(1, 20)


async def test_streak_survives_export_and_import(client, user):
    await client.post(f"{API}/tasks", json={"title": "Guitar", "recurrence": DAILY, "due_at": utcnow().isoformat()})
    [task] = [t for t in (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"] if t["title"] == "Guitar"]
    done = (await client.post(f"{API}/tasks/{task['id']}/complete")).json()
    assert done["streak"] == {"current": 1, "best": 1}
    data = (await client.get(f"{API}/settings/export")).json()
    res = await client.post(f"{API}/settings/import", json={"data": data, "mode": "replace"})
    assert res.status_code == 200, res.text
    items = (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"]
    assert [t["streak"]["current"] for t in items if t["title"] == "Guitar" and t["status"] == "active"] == [1]
    # Imported streaks are not trusted: a too small best is corrected and broken data is dropped.
    assert recurring.clean_streak_state({"count": 3, "best": 1, "last_due": "2031-01-01", "last_done": "2031-01-01"})["best"] == 3
    assert recurring.clean_streak_state({"count": "x"}) is None and recurring.clean_streak_state([1]) is None
