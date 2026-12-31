"""Hybrid priority engine — deterministic scoring half.

The rule engine is always available and explains every point it awards. AI-suggested priorities
(from the LangGraph enrichment flow) are merged in the task service: a manual override always wins,
and the rule breakdown is always kept for transparency.

Used by ``services.tasks`` for every task and by the AI pipeline for drafts. No model is called here.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import ensure_utc, get_zone
from app.models.enums import PRIORITY_CODES, PRIORITY_LABELS
from app.models.task import Category, Task, TaskDependency

# Score needed for each level. Anything below P2_THRESHOLD is P3 (Low).
MAX_SCORE = 100
P0_THRESHOLD = 50
P1_THRESHOLD = 34
P2_THRESHOLD = 18

# Wording lists, matched as whole words in the title, description and notes.
STRONG_URGENCY = [
    "urgent", "asap", "as soon as possible", "immediately", "critical", "emergency", "right away",
    "right now", "last chance", "deadline is today", "overdue", "time sensitive", "time-sensitive",
]
MEDIUM_URGENCY = [
    "important", "priority", "must", "need to", "don't forget", "do not forget", "before eod",
    "eod", "today",
]
IMPACT_KEYWORDS = [
    "interview", "offer", "recruiter", "hiring", "client", "manager", "boss", "exam", "deadline",
    "presentation", "invoice", "tax", "rent", "doctor", "thesis", "demo", "deploy", "release",
    "stakeholder", "investor", "salary", "visa", "renewal", "flight", "contract", "customer",
    "production", "outage",
]
# Tags that count as the user saying "this matters".
SIGNAL_TAGS = {"important", "vip", "urgent", "critical", "must", "top-priority"}

# Extra impact points for a task linked to a job application, by stage of the application.
JOB_STAGE_BONUS = {
    "follow_up_required": 2,
    "applied": 1,
    "interview_scheduled": 4,
    "interview_completed": 2,
    "offer_received": 3,
}


def _has(text: str, words: list[str]) -> bool:
    # Like \b, but it also works for phrases that contain spaces or hyphens.
    for w in words:
        if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text):
            return True
    return False


def _fmt_hours(hours: float) -> str:
    if hours < 1:
        return f"{max(1, int(round(hours * 60)))}m"
    if hours < 48:
        return f"{int(round(hours))}h"
    return f"{int(round(hours / 24))}d"


# One line of the score breakdown shown to the user. ``max_points`` is the maximum at normal weight.
@dataclass
class PriorityFactor:
    key: str
    label: str
    points: float
    max_points: float
    detail: str

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "points": round(self.points, 1),
            "max": self.max_points,
            "detail": self.detail,
        }


# Result of the rule engine. ``factors`` holds the dicts from PriorityFactor.as_dict(), ready to store.
@dataclass
class PriorityResult:
    score: int
    priority: int
    factors: list[PriorityFactor] = field(default_factory=list)
    explanation: str = ""
    suggested_due_at: datetime | None = None
    suggested_due_reason: str | None = None


def priority_label(priority: int) -> str:
    return f"{PRIORITY_CODES.get(priority, 'P?')} {PRIORITY_LABELS.get(priority, 'Medium')}"


def score_to_priority(score: int) -> int:
    """Turn a 0-100 score into a priority, 0 (Critical) to 3 (Low)."""
    if score >= P0_THRESHOLD:
        return 0
    if score >= P1_THRESHOLD:
        return 1
    if score >= P2_THRESHOLD:
        return 2
    return 3


def suggest_due_for(priority: int, now_utc: datetime, tz_name: str) -> tuple[datetime | None, str | None]:
    """Rule-based deadline suggestion for high-priority tasks that have no date yet."""
    if priority > 1:
        return None, None
    tz = get_zone(tz_name)
    local = ensure_utc(now_utc).astimezone(tz)
    if priority == 0:
        # Before 16:00 there is still time today; later than that, suggest tomorrow morning.
        if local.hour < 16:
            target = datetime.combine(local.date(), time(17, 0), tzinfo=tz)
        else:
            target = datetime.combine(local.date() + timedelta(days=1), time(10, 0), tzinfo=tz)
        reason = "Rule engine: critical tasks without a date are suggested for today (or first thing tomorrow)."
    else:
        target = datetime.combine(local.date() + timedelta(days=1), time(17, 0), tzinfo=tz)
        reason = "Rule engine: high-priority tasks without a date are suggested for tomorrow afternoon."
    return target.astimezone(ensure_utc(now_utc).tzinfo or tz).astimezone(get_zone("UTC")), reason


def evaluate_priority(
    *,
    title: str,
    description: str | None = None,
    notes: str | None = None,
    due_at: datetime | None = None,
    estimate_minutes: int | None = None,
    category: Category | None = None,
    category_slug: str | None = None,
    focus_categories: list[str] | None = None,
    weights: dict | None = None,
    blocks_count: int = 0,
    open_dependencies: int = 0,
    tags: list[str] | None = None,
    job_stage: str | None = None,
    now: datetime | None = None,
    history: dict | None = None,
) -> PriorityResult:
    """Score a task from 0 to 100 and explain the result. Pure function, no database access.

    Adds up eight factors. ``weights`` are the user's own settings, ``history`` comes from
    compute_history(), and ``blocks_count``/``open_dependencies`` from dependency_stats().
    """
    now = ensure_utc(now) or datetime.now(ensure_utc(datetime.now()).tzinfo)
    assert now is not None
    from datetime import timezone

    now = now.astimezone(timezone.utc)
    weights = weights or {}
    # Keep user weights within 0.5-1.5, so that no setting can switch a factor off or let it dominate.
    w_deadline = min(1.5, max(0.5, float(weights.get("deadline", 1.0))))
    w_impact = min(1.5, max(0.5, float(weights.get("impact", 1.0))))
    w_urgency = min(1.5, max(0.5, float(weights.get("urgency", 1.0))))
    focus = set(focus_categories or [])
    due_at = ensure_utc(due_at)
    tags_lower = {t.lower() for t in (tags or [])}
    text = " ".join(filter(None, [title, description, notes])).lower()

    factors: list[PriorityFactor] = []

    # 1. Deadline proximity
    hours_left: float | None = None
    deadline_pts = 0.0
    deadline_detail = "No deadline set"
    if due_at is not None:
        hours_left = (due_at - now).total_seconds() / 3600.0
        if hours_left <= 0:
            deadline_pts, deadline_detail = 28.0, "Deadline has passed"
        elif hours_left <= 3:
            deadline_pts, deadline_detail = 28.0, f"Due in {_fmt_hours(hours_left)}"
        elif hours_left <= 8:
            deadline_pts, deadline_detail = 26.0, f"Due in {_fmt_hours(hours_left)}"
        elif hours_left <= 24:
            deadline_pts, deadline_detail = 22.0, f"Due in {_fmt_hours(hours_left)}"
        elif hours_left <= 48:
            deadline_pts, deadline_detail = 18.0, f"Due in {_fmt_hours(hours_left)}"
        elif hours_left <= 72:
            deadline_pts, deadline_detail = 15.0, f"Due in {_fmt_hours(hours_left)}"
        elif hours_left <= 168:
            deadline_pts, deadline_detail = 10.0, f"Due in {_fmt_hours(hours_left)}"
        elif hours_left <= 336:
            deadline_pts, deadline_detail = 5.0, f"Due in {_fmt_hours(hours_left)}"
        else:
            deadline_pts, deadline_detail = 2.0, f"Due in {_fmt_hours(hours_left)}"
    factors.append(PriorityFactor("deadline", "Deadline proximity", deadline_pts * w_deadline, 28, deadline_detail))

    # 2. Overdue duration
    overdue_pts = 0.0
    overdue_detail = "Not overdue"
    if hours_left is not None and hours_left < 0:
        late_days = -hours_left / 24.0
        if late_days < 1:
            overdue_pts, overdue_detail = 5.0, f"Overdue by {_fmt_hours(-hours_left)}"
        elif late_days < 3:
            overdue_pts, overdue_detail = 8.0, f"Overdue by {late_days:.1f} days"
        elif late_days < 7:
            overdue_pts, overdue_detail = 11.0, f"Overdue by {late_days:.1f} days"
        else:
            overdue_pts, overdue_detail = 14.0, f"Overdue by {late_days:.0f} days"
    factors.append(PriorityFactor("overdue", "Overdue duration", overdue_pts * w_deadline, 14, overdue_detail))

    # 3. Urgency wording
    urgency_pts = 0.0
    urgency_detail = "No urgency cues"
    strong_hits = [w for w in STRONG_URGENCY if _has(text, [w])]
    medium_hits = [w for w in MEDIUM_URGENCY if _has(text, [w])]
    if strong_hits:
        urgency_pts, urgency_detail = 10.0, f"Urgency wording: \"{strong_hits[0]}\""
    elif medium_hits:
        urgency_pts, urgency_detail = 5.0, f"Wording: \"{medium_hits[0]}\""
    factors.append(PriorityFactor("urgency", "Urgency language", urgency_pts * w_urgency, 10, urgency_detail))

    # 4. Impact / importance
    slug = category.slug if category else (category_slug or "other")
    base = float(category.base_weight if category else 4)
    impact_pts = min(14.0, base)
    impact_bits = []
    if category:
        impact_bits.append(f"{category.name} weight {int(base)}")
    if slug in focus:
        impact_pts += 5
        impact_bits.append("focus area +5")
    hits = [w for w in IMPACT_KEYWORDS if _has(text, [w])]
    if hits:
        bonus = 3.0 if len(hits) == 1 else 5.0
        impact_pts += bonus
        impact_bits.append(f"keywords ({', '.join(hits[:3])}) +{int(bonus)}")
    if job_stage and job_stage in JOB_STAGE_BONUS:
        impact_pts += JOB_STAGE_BONUS[job_stage]
        impact_bits.append(f"application stage {job_stage.replace('_', ' ')} +{JOB_STAGE_BONUS[job_stage]}")
    impact_cap = 22.0
    impact_raw = min(impact_cap, impact_pts)
    factors.append(
        PriorityFactor("impact", "Impact & importance", impact_raw * w_impact, 22,
                       "; ".join(impact_bits) if impact_bits else "General task")
    )

    # 5. Dependency leverage. Only tasks that wait for this one give points; waiting on others is
    # just mentioned.
    deps_pts = 0.0
    if blocks_count >= 4:
        deps_pts = 10.0
    elif blocks_count == 3:
        deps_pts = 9.0
    elif blocks_count == 2:
        deps_pts = 7.0
    elif blocks_count == 1:
        deps_pts = 5.0
    deps_detail = (
        f"Blocks {blocks_count} task{'s' if blocks_count != 1 else ''}" if blocks_count
        else ("Waiting on other tasks" if open_dependencies else "Independent task")
    )
    factors.append(PriorityFactor("dependencies", "Dependency leverage", deps_pts, 10, deps_detail))

    # 6. Effort fit
    effort_pts = 1.0
    effort_detail = "Effort not estimated"
    if estimate_minutes:
        if estimate_minutes <= 15:
            effort_pts, effort_detail = 3.0, f"Quick win ({estimate_minutes}m)"
        elif estimate_minutes <= 30:
            effort_pts, effort_detail = 2.0, f"Short task ({estimate_minutes}m)"
        elif estimate_minutes <= 60:
            effort_pts, effort_detail = 1.0, f"About an hour ({estimate_minutes}m)"
        else:
            effort_pts, effort_detail = 0.0, f"Large task ({estimate_minutes}m)"
        # A big task with a deadline within two days needs an early start.
        if estimate_minutes >= 120 and hours_left is not None and 0 < hours_left <= 48:
            effort_pts = min(5.0, effort_pts + 2.0)
            effort_detail += " — start early before its deadline"
    factors.append(PriorityFactor("effort", "Effort fit", effort_pts, 6, effort_detail))

    # 7. User signals (tags / explicit marks)
    signal_pts = 3.0 if (tags_lower & SIGNAL_TAGS) else 0.0
    signal_detail = (
        f"Tagged {', '.join(sorted(tags_lower & SIGNAL_TAGS))}" if signal_pts else "No explicit importance tag"
    )
    factors.append(PriorityFactor("signal", "Your signals", signal_pts, 5, signal_detail))

    # 8. Historical pattern
    pattern_pts = 0.0
    pattern_detail = "Not enough history yet"
    cat_hist = (history or {}).get(slug) if history else None
    # Fewer than 3 finished tasks with a due date is too little to call a pattern.
    if cat_hist and cat_hist.get("completed_with_due", 0) >= 3:
        late_rate = cat_hist.get("late_rate", 0.0)
        if late_rate >= 0.6:
            pattern_pts, pattern_detail = 5.0, f"{int(round(late_rate * 100))}% of this category finished late"
        elif late_rate >= 0.35:
            pattern_pts, pattern_detail = 3.0, f"{int(round(late_rate * 100))}% of this category finished late"
        else:
            pattern_detail = f"{int(round(late_rate * 100))}% late historically — usually on time"
    factors.append(PriorityFactor("pattern", "Historical pattern", pattern_pts, 5, pattern_detail))

    raw_score = sum(f.points for f in factors)
    score = int(max(0, min(MAX_SCORE, round(raw_score))))
    priority = score_to_priority(score)

    # Name the three strongest factors in the one-line explanation.
    ranked = sorted([f for f in factors if f.points > 0], key=lambda f: -f.points)[:3]
    driver_text = "; ".join(
        f"{f.label.lower()} ({f.points:g}/{f.max_points:g}) — {f.detail[:80]}" for f in ranked
    ) or "no strong signals yet"
    explanation = f"{priority_label(priority)} · {score}/100. Driven by {driver_text}. Rule engine."

    return PriorityResult(score=score, priority=priority, factors=[f.as_dict() for f in factors], explanation=explanation)


async def compute_history(db: AsyncSession, user_id: uuid.UUID) -> dict[str, dict]:
    """Historical completion patterns per category slug (late rates etc.)."""
    rows = (
        await db.execute(
            select(Task.category_id, Task.status, Task.due_at, Task.completed_at, Task.created_at, Task.priority)
            .where(Task.user_id == user_id, Task.parent_id.is_(None))
        )
    ).all()
    cats = (await db.execute(select(Category).where(Category.user_id == user_id))).scalars().all()
    by_id = {c.id: c.slug for c in cats}
    history: dict[str, dict] = {
        c.slug: {"total": 0, "completed": 0, "completed_with_due": 0, "late": 0, "late_rate": 0.0, "avg_hours": None}
        for c in cats
    }
    for row in rows:
        slug = by_id.get(row.category_id, "other")
        h = history.setdefault(slug, {"total": 0, "completed": 0, "completed_with_due": 0, "late": 0, "late_rate": 0.0, "avg_hours": None})
        h["total"] += 1
        if row.status == "completed" and row.completed_at:
            h["completed"] += 1
            completed_at = ensure_utc(row.completed_at)
            created_at = ensure_utc(row.created_at)
            if completed_at and created_at:
                hours = (completed_at - created_at).total_seconds() / 3600.0
                # A moving average in which later rows count more, not the exact mean.
                h["avg_hours"] = hours if h["avg_hours"] is None else (h["avg_hours"] + hours) / 2
            if row.due_at:
                h["completed_with_due"] += 1
                due_at = ensure_utc(row.due_at)
                if due_at and completed_at and completed_at > due_at:
                    h["late"] += 1
    for h in history.values():
        if h["completed_with_due"]:
            h["late_rate"] = h["late"] / h["completed_with_due"]
    return history


async def dependency_stats(db: AsyncSession, user_id: uuid.UUID, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
    """For each task id, return {"blocks": open dependents count, "open_deps": incomplete dependencies}."""
    result: dict[uuid.UUID, dict[str, int]] = {tid: {"blocks": 0, "open_deps": 0} for tid in task_ids}
    if not task_ids:
        return result
    rows = (
        await db.execute(
            select(TaskDependency.task_id, TaskDependency.depends_on_task_id)
            .where(TaskDependency.task_id.in_(task_ids) | TaskDependency.depends_on_task_id.in_(task_ids))
        )
    ).all()
    related_ids = {r[0] for r in rows} | {r[1] for r in rows}
    statuses = dict(
        (await db.execute(select(Task.id, Task.status).where(Task.user_id == user_id, Task.id.in_(related_ids)))).all()
    ) if related_ids else {}
    for task_id, dep_id in rows:
        if task_id in result and statuses.get(dep_id) == "active":
            result[task_id]["open_deps"] += 1
        if dep_id in result and statuses.get(task_id) == "active":
            result[dep_id]["blocks"] += 1
    return result
