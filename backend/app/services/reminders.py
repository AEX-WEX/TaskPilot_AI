"""DB-backed reminders and the scheduler tick.

Every reminder is a row with a unique dedupe key and `sent_at`. The scheduler process polls due
rows (`sent_at IS NULL AND scheduled_at <= now`), so:
  * reminders survive restarts (they live in Postgres),
  * missed schedules are delivered on the next tick,
  * duplicate delivery is impossible (dedupe keys + sent_at + SKIP LOCKED).

Task and job services call the ``sync_*`` functions after each change. ``workers.scheduler`` calls
``run_scheduler_tick``, which turns due rows into in-app notifications.
"""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.timeutil import day_bounds_utc, ensure_utc, get_zone, iso, local_date_str, utcnow
from app.models.ai import AIUsageLog  # noqa: F401  (ensures metadata import ordering)
from app.models.enums import JOB_ACTIVE_STAGES
from app.models.job import JobApplication
from app.models.productivity import Notification, Reminder
from app.models.task import Category, Task
from app.models.user import User, UserPreference
from app.services.notifications import create_notification
from app.services.recurrence import is_daily, streak_view

log = get_logger("reminders")


def _min_dt(a: datetime, b: datetime) -> datetime:
    return a if a <= b else b


def _fmt_local(dt: datetime, tz_name: str) -> str:
    return ensure_utc(dt).astimezone(get_zone(tz_name)).strftime("%a %d %b, %H:%M")  # type: ignore[union-attr]


async def _add_reminder(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: str,
    scheduled_at: datetime,
    dedupe_key: str,
    task_id: uuid.UUID | None = None,
    job_application_id: uuid.UUID | None = None,
    payload: dict | None = None,
) -> Reminder | None:
    """Save a reminder unless one with the same dedupe key exists (then returns None). No commit."""
    exists = (await db.execute(select(Reminder.id).where(Reminder.dedupe_key == dedupe_key))).scalar_one_or_none()
    if exists:
        return None
    row = Reminder(
        user_id=user_id,
        task_id=task_id,
        job_application_id=job_application_id,
        kind=kind,
        scheduled_at=ensure_utc(scheduled_at),
        dedupe_key=dedupe_key[:255],
        payload=payload,
    )
    # Guard against a concurrent scheduler tick inserting the same dedupe key.
    # The savepoint keeps the rest of the transaction usable when the insert fails.
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except Exception:
        return None
    return row


async def remove_task_reminders(db: AsyncSession, task_id: uuid.UUID, *, only_pending: bool = True) -> None:
    """Delete a task's reminders. Does not commit.

    By default sent ones stay: their dedupe key prevents the same reminder from going out twice.
    """
    stmt = delete(Reminder).where(Reminder.task_id == task_id)
    if only_pending:
        stmt = stmt.where(Reminder.sent_at.is_(None))
    await db.execute(stmt)


async def sync_task_reminders(
    db: AsyncSession, task: Task, *, lead_minutes: int = 60, now: datetime | None = None, tz_name: str = "UTC"
) -> None:
    """Re-create pending deadline/overdue reminders for a task. Does not commit.

    Call it after any change to the due date, status or repeat rule. The due date is part of the dedupe
    key, so a new date gives new reminders. Subtasks, closed tasks and undated tasks have none.
    """
    now = ensure_utc(now) or utcnow()
    await remove_task_reminders(db, task.id, only_pending=True)
    if task.status != "active" or task.parent_id is not None or task.due_at is None:
        return
    due = ensure_utc(task.due_at)
    assert due is not None and now is not None
    due_key = iso(due)
    overdue_after = timedelta(minutes=15)
    if is_daily(task.recurrence):
        # A daily task has a time to do it rather than a deadline: remind then, and once more later.
        lead_minutes, overdue_after = 0, timedelta(hours=2)
    lead = timedelta(minutes=max(0, int(lead_minutes)))

    if due > now:
        deadline_at = due - lead
        # The lead time has already started: remind right away.
        if deadline_at <= now:
            deadline_at = now + timedelta(seconds=5)
        await _add_reminder(
            db,
            user_id=task.user_id,
            kind="deadline",
            scheduled_at=deadline_at,
            dedupe_key=f"task:{task.id}:deadline:{due_key}:{lead_minutes}",
            task_id=task.id,
            payload={"title": task.title, "tz": tz_name},
        )
        overdue_at = due + overdue_after
    else:
        # Already overdue when scheduled/edited: deliver one catch-up reminder.
        await _add_reminder(
            db,
            user_id=task.user_id,
            kind="overdue",
            scheduled_at=now + timedelta(seconds=5),
            dedupe_key=f"task:{task.id}:overdue:{due_key}",
            task_id=task.id,
            payload={"title": task.title, "tz": tz_name},
        )
        return

    await _add_reminder(
        db,
        user_id=task.user_id,
        kind="overdue",
        scheduled_at=overdue_at,
        dedupe_key=f"task:{task.id}:overdue:{due_key}",
        task_id=task.id,
        payload={"title": task.title, "tz": tz_name},
    )


async def remove_job_reminders(db: AsyncSession, job_id: uuid.UUID, *, only_pending: bool = True) -> None:
    stmt = delete(Reminder).where(Reminder.job_application_id == job_id)
    if only_pending:
        stmt = stmt.where(Reminder.sent_at.is_(None))
    await db.execute(stmt)


async def sync_job_reminders(
    db: AsyncSession, job: JobApplication, *, lead_minutes: int = 60, now: datetime | None = None
) -> None:
    """Re-create pending interview and follow-up reminders for a job application. Does not commit.

    An interview gives two (24 hours and 1 hour before). Closed applications have none.
    """
    now = ensure_utc(now) or utcnow()
    await remove_job_reminders(db, job.id, only_pending=True)
    if job.stage in {"rejected", "withdrawn"}:
        return
    if job.interview_at:
        interview = ensure_utc(job.interview_at)
        assert interview is not None
        if interview > now:
            for label, offset in (("24h", timedelta(hours=24)), ("1h", timedelta(hours=1))):
                at = interview - offset
                if at <= now:
                    at = now + timedelta(seconds=5)
                await _add_reminder(
                    db,
                    user_id=job.user_id,
                    kind="interview",
                    scheduled_at=at,
                    dedupe_key=f"job:{job.id}:interview:{iso(interview)}:{label}",
                    job_application_id=job.id,
                    payload={"label": label, "company": job.company, "role": job.role},
                )
    if job.follow_up_at and job.stage not in {"offer_received"}:
        follow = ensure_utc(job.follow_up_at)
        assert follow is not None
        # A follow-up that is less than a day late is still worth one reminder.
        if follow > now - timedelta(days=1):
            at = follow - timedelta(minutes=max(0, int(lead_minutes)))
            if at <= now:
                at = now + timedelta(seconds=5)
            await _add_reminder(
                db,
                user_id=job.user_id,
                kind="followup",
                scheduled_at=at,
                dedupe_key=f"job:{job.id}:followup:{iso(follow)}",
                job_application_id=job.id,
                payload={"company": job.company, "role": job.role},
            )


async def _deliver(db: AsyncSession, reminder: Reminder, now: datetime) -> bool:
    """Turn a due reminder row into a notification. Returns True if a notification was created.

    The task or job is read again, because it may have been closed or deleted since the reminder was
    planned. In that case nothing is sent.
    """
    user = await db.get(User, reminder.user_id)
    tz_name = user.timezone if user else "UTC"
    notification_id = reminder.id

    if reminder.kind in {"deadline", "overdue"} and reminder.task_id:
        task = await db.get(Task, reminder.task_id)
        if task is None or task.status != "active" or task.due_at is None:
            return False
        due = ensure_utc(task.due_at)
        assert due is not None
        local_due = _fmt_local(due, tz_name)
        if reminder.kind == "deadline":
            if now >= due:
                title = f"Due now: {task.title}"
            else:
                title = f"Due soon: {task.title}"
            body = f"Scheduled for {local_due}."
            kind = "deadline"
        else:
            title = f"Overdue: {task.title}"
            body = f"Was due {local_due} and is still open."
            kind = "overdue"
        # Daily tasks talk about the streak instead of a deadline.
        if is_daily(task.recurrence):
            streak = (streak_view(task, tz_name, now) or {}).get("current", 0)
            title = f"{'Time for' if kind == 'deadline' else 'Still to do'}: {task.title}"
            body = f"Do it today to keep your streak of {streak}." if streak else "Do it today to start a streak."
        link = f"/today?task={task.id}"
        note = await create_notification(
            db, user_id=reminder.user_id, kind=kind, title=title, body=body, link=link,
            entity_type="task", entity_id=str(task.id), dedupe_key=reminder.dedupe_key,
        )
        return note is not None

    if reminder.kind in {"interview", "followup"} and reminder.job_application_id:
        job = await db.get(JobApplication, reminder.job_application_id)
        if job is None or job.stage not in JOB_ACTIVE_STAGES:
            return False
        link = f"/jobs?application={job.id}"
        if reminder.kind == "interview" and job.interview_at:
            when = _fmt_local(job.interview_at, tz_name)
            label = (reminder.payload or {}).get("label", "")
            lead_text = "in 24 hours" if label == "24h" else "in about an hour"
            title = f"Interview {lead_text}: {job.company}"
            body = f"{job.role} — {when}."
            kind = "interview"
        elif reminder.kind == "followup":
            title = f"Follow up with {job.company}"
            body = f"{job.role} — it's time to check in with {(job.recruiter_name or 'the recruiter')}."
            kind = "followup"
        else:
            return False
        note = await create_notification(
            db, user_id=reminder.user_id, kind=kind, title=title, body=body, link=link,
            entity_type="job_application", entity_id=str(job.id), dedupe_key=reminder.dedupe_key,
        )
        return note is not None

    if reminder.kind == "custom":
        payload = reminder.payload or {}
        note = await create_notification(
            db, user_id=reminder.user_id, kind="custom", title=payload.get("title", "Reminder"),
            body=payload.get("body", ""), link=payload.get("link"), dedupe_key=reminder.dedupe_key,
        )
        return note is not None
    return False


def _parse_hhmm(value: str, default: time) -> time:
    """Parse a "HH:MM" setting, or return the default if it is not valid."""
    try:
        hh, mm = value.split(":")
        return time(int(hh), int(mm))
    except Exception:
        return default


async def _maybe_send_summaries(db: AsyncSession, now: datetime) -> int:
    """Create the daily and weekly summary notifications that are due. Does not commit.

    Times are in each user's timezone. The check is "at or after" the chosen time, so a summary missed
    while the scheduler was down is still sent later that day. The dedupe key (one per user and day or
    week) keeps it to one.
    """
    created = 0
    users = (await db.execute(select(User))).scalars().all()
    for user in users:
        prefs = await db.get(UserPreference, user.id)
        if prefs is None:
            continue
        tz = get_zone(user.timezone)
        local = now.astimezone(tz)
        local_date = local.date().isoformat()

        if prefs.daily_summary_enabled:
            target = _parse_hhmm(prefs.daily_summary_time, time(8, 30))
            if local.time() >= target:
                dedupe = f"summary:daily:{user.id}:{local_date}"
                exists = (await db.execute(select(Notification.id).where(Notification.dedupe_key == dedupe))).scalar_one_or_none()
                if not exists:
                    start_utc, end_utc = day_bounds_utc(user.timezone, now)
                    active = (
                        await db.execute(select(Task).where(Task.user_id == user.id, Task.parent_id.is_(None), Task.status == "active"))
                    ).scalars().all()
                    completed_today = sum(
                        1 for t in active if t.completed_at and start_utc <= ensure_utc(t.completed_at) < end_utc  # type: ignore[operator]
                    )
                    # completed tasks are not in `active`; count from all tasks
                    all_tasks = (
                        await db.execute(select(Task).where(Task.user_id == user.id, Task.parent_id.is_(None)))
                    ).scalars().all()
                    completed_today = sum(
                        1 for t in all_tasks
                        if t.completed_at and start_utc <= ensure_utc(t.completed_at) < end_utc  # type: ignore[operator]
                    )
                    open_now = [t for t in all_tasks if t.status == "active"]
                    overdue = [t for t in open_now if t.due_at and ensure_utc(t.due_at) < now]  # type: ignore[operator]
                    due_today = [
                        t for t in open_now
                        if t.due_at and start_utc <= ensure_utc(t.due_at) < end_utc  # type: ignore[operator]
                    ]
                    # Most important open task; the earliest due date decides a tie, and no date comes last.
                    top = sorted(open_now, key=lambda t: (t.priority, ensure_utc(t.due_at) or datetime.max.replace(tzinfo=timezone.utc)))[:1]
                    parts = [
                        f"{completed_today} task{'s' if completed_today != 1 else ''} completed today",
                        f"{len(due_today)} due today",
                        f"{len(overdue)} overdue",
                    ]
                    body = " · ".join(parts) + "."
                    if top:
                        body += f" Top priority: {top[0].title}."
                    note = await create_notification(
                        db, user_id=user.id, kind="daily_summary", title="Your day at a glance",
                        body=body, link="/dashboard", dedupe_key=dedupe,
                    )
                    if note:
                        created += 1

        if prefs.weekly_summary_enabled and local.weekday() == prefs.weekly_summary_day:
            target = _parse_hhmm(prefs.weekly_summary_time, time(18, 0))
            if local.time() >= target:
                monday = local.date() - timedelta(days=local.weekday())
                dedupe = f"summary:weekly:{user.id}:{monday.isoformat()}"
                exists = (await db.execute(select(Notification.id).where(Notification.dedupe_key == dedupe))).scalar_one_or_none()
                if not exists:
                    week_start = datetime.combine(monday, time.min, tzinfo=tz).astimezone(timezone.utc)
                    all_tasks = (
                        await db.execute(select(Task).where(Task.user_id == user.id, Task.parent_id.is_(None)))
                    ).scalars().all()
                    completed = [
                        t for t in all_tasks
                        if t.completed_at and week_start <= ensure_utc(t.completed_at) <= now  # type: ignore[operator]
                    ]
                    created_week = [
                        t for t in all_tasks if week_start <= ensure_utc(t.created_at) <= now  # type: ignore[operator]
                    ]
                    remaining = sum(1 for t in all_tasks if t.status == "active")
                    body = (
                        f"{len(completed)} completed this week, {len(created_week)} created, {remaining} still open."
                    )
                    note = await create_notification(
                        db, user_id=user.id, kind="weekly_summary", title="Your weekly review is ready",
                        body=body, link="/analytics", dedupe_key=dedupe,
                    )
                    if note:
                        created += 1
    return created


async def run_scheduler_tick(db: AsyncSession, *, now: datetime | None = None, limit: int = 200) -> dict:
    """One idempotent scheduler pass: deliver due reminders, summaries and repair recurring tasks.

    Also moves missed daily tasks and empties expired trash. Each step commits by itself, so an error in
    one step does not undo the work of the steps before it. Returns counters for the log.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    stats = {"missed_days": 0, "delivered": 0, "skipped": 0, "suppressed": 0, "summaries": 0, "recurring_spawned": 0, "errors": 0}

    # First, so that a reminder for a day that has passed is replaced by today's.
    try:
        from app.services import tasks as tasks_service

        stats["missed_days"] = await tasks_service.roll_missed_daily_tasks(db, now=now)
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        log.warning("missed_days_failed", error=str(exc))
        stats["errors"] += 1

    stmt = (
        select(Reminder)
        .where(Reminder.sent_at.is_(None), Reminder.scheduled_at <= now)
        .order_by(Reminder.scheduled_at.asc())
        .limit(limit)
    )
    # Skip rows another process is delivering right now. Only PostgreSQL supports this.
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    due = list((await db.execute(stmt)).scalars().all())
    for reminder in due:
        try:
            created = await _deliver(db, reminder, now)
            # Also marked when nothing was sent, so an outdated reminder is not tried again.
            reminder.sent_at = now
            if created:
                stats["delivered"] += 1
            else:
                stats["suppressed"] += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("reminder_delivery_failed", reminder_id=str(reminder.id), error=str(exc))
            stats["errors"] += 1
            await db.rollback()
    await db.commit()

    try:
        stats["summaries"] = await _maybe_send_summaries(db, now)
        await db.commit()
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        log.warning("summary_generation_failed", error=str(exc))
        stats["errors"] += 1

    # Repair path: recurring tasks that completed but somehow have no successor yet.
    try:
        repaired = await tasks_service.repair_missing_recurrences(db, now=now)
        stats["recurring_spawned"] += repaired
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        log.warning("recurrence_repair_failed", error=str(exc))
        stats["errors"] += 1

    try:
        from app.services import trash

        stats["purged"] = await trash.purge_expired(db, now)
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        log.warning("trash_purge_failed", error=str(exc))
        stats["errors"] += 1

    return stats
