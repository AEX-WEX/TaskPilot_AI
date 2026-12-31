"""Deterministic, DB-grounded answers about the user's tasks.

These templates answer the most common data questions without any model, so answers stay exact
even when every LLM is offline. Open-ended questions fall through to LLM synthesis grounded in the
same context snapshot.

Used by the ``answer_query`` node in app/graphs/task_graph.py. The input is always the snapshot from
``app.services.context.build_context``, which is already limited to the signed-in user. Nothing here
touches the database. Lists in the snapshot are cut short, so totals must come from ``counts``.
"""
from __future__ import annotations

import re

from app.services.context import format_task_list

# Keyword tests for the question. One question can match several of them, so the order of the checks
# in answer_structured_query decides which topic wins.
_COUNT_RE = re.compile(r"\b(how many|count|number of)\b", re.I)
_OVERDUE_RE = re.compile(r"\b(overdue|past due|late)\b", re.I)
_COMPLETED_RE = re.compile(r"\b(completed|finished|done|closed|accomplish\w*)\b", re.I)
_TODAY_RE = re.compile(r"\b(today|tonight|this morning|this afternoon|this evening)\b", re.I)
_UPCOMING_RE = re.compile(r"\b(upcoming|next week|coming up|later this week|scheduled|tomorrow)\b", re.I)
_HIGH_RE = re.compile(r"\b(high[- ]priority|most important|top priorit\w*|urgent|priorit\w*|top tasks?|focus)\b", re.I)
_INBOX_RE = re.compile(r"\b(inbox|unscheduled|no due date|without a date|undated|backlog)\b", re.I)
_SUMMARY_RE = re.compile(r"\b(summar\w*|overview|on my plate|status|what do i have|what'?s going on|catch me up|my day|my work|productivity)\b", re.I)
_ALL_RE = re.compile(r"\b(all tasks|all my tasks|active tasks|open tasks|my tasks|everything|pending tasks|task list|list tasks|show tasks)\b", re.I)
_INBOX_NO_DUE_RE = re.compile(r"\b(no due date|without a date|unscheduled|undated)\b", re.I)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def counts_line(context: dict) -> str:
    """One-line summary of the main totals, in markdown."""
    c = context["counts"]
    return (
        f"**{_plural(c['active'], 'active task')}** · {c['overdue']} overdue · {c['due_today']} due today · "
        f"{c['high_priority_p0_p1']} high priority · {c['completed_today']} finished today"
    )


def build_overview(context: dict) -> str:
    """General overview in markdown. Also the fallback answer when the AI model fails or returns nothing."""
    c = context["counts"]
    tasks = context["tasks"]
    lines = [counts_line(context), ""]
    if tasks["overdue"]:
        lines.append("**Needs attention (overdue)**")
        lines.append(format_task_list(tasks["overdue"][:5], empty=""))
        lines.append("")
    if tasks["due_today"]:
        lines.append("**Due today**")
        lines.append(format_task_list(tasks["due_today"][:6], empty=""))
        lines.append("")
    if tasks["high_priority"]:
        lines.append("**High priority**")
        lines.append(format_task_list(tasks["high_priority"][:5], empty=""))
        lines.append("")
    # Nothing is pressing: show the best-ranked open tasks so the answer is not empty.
    if not tasks["overdue"] and not tasks["due_today"] and not tasks["high_priority"]:
        if tasks["top_ranked"]:
            lines.append("**Open tasks**")
            lines.append(format_task_list(tasks["top_ranked"][:6], empty=""))
        else:
            lines.append("Nothing is open right now. Capture a task in natural language whenever you are ready.")
    return "\n".join(lines).strip()


def answer_structured_query(question: str, context: dict) -> tuple[str, dict] | None:
    """Return (markdown answer, meta) when the question matches a deterministic pattern.

    Returns None when nothing matches; the caller then asks an AI model. Checks run from specific to
    general, and the first match wins."""
    q = question.strip()
    c = context["counts"]
    tasks = context["tasks"]

    # Counts ---------------------------------------------------------------
    # "How many ..." questions come first: they also contain words like "overdue" or "today", but
    # need a number and not a list.
    if _COUNT_RE.search(q):
        if _OVERDUE_RE.search(q):
            n = c["overdue"]
            text = f"You have **{_plural(n, 'overdue task')}**." + ("\n\n" + format_task_list(tasks["overdue"], empty="") if n else "")
            return text, {"answer_kind": "counts", "topic": "overdue"}
        if _COMPLETED_RE.search(q):
            if re.search(r"\b(week|7 days)\b", q):
                n = c["completed_last_7_days"]
                return f"You completed **{_plural(n, 'task')}** in the last 7 days ({c['completed_today']} today).", {"answer_kind": "counts", "topic": "completed_week"}
            n = c["completed_today"]
            extra = ""
            if tasks["recently_completed"]:
                extra = "\n\n" + format_task_list(tasks["recently_completed"], empty="")
            return f"You completed **{_plural(n, 'task')}** today.", {"answer_kind": "counts", "topic": "completed_today"}
        if _TODAY_RE.search(q):
            return f"You have **{_plural(c['due_today'], 'task')} due today**" + (f" and {c['overdue']} overdue." if c["overdue"] else "."), {"answer_kind": "counts", "topic": "today"}
        if _HIGH_RE.search(q):
            return f"You have **{_plural(c['high_priority_p0_p1'], 'high-priority task')}** (P0 or P1) open.", {"answer_kind": "counts", "topic": "high_priority"}
        # A count question without a known topic gets all the totals.
        return (
            f"Right now you have **{_plural(c['active'], 'active task')}**: "
            f"{c['overdue']} overdue, {c['due_today']} due today, {c['upcoming']} upcoming, "
            f"{c['inbox_no_due']} without a date, and {c['high_priority_p0_p1']} high priority (P0–P1). "
            f"You have finished {c['completed_today']} today and {c['completed_last_7_days']} in the last 7 days.",
            {"answer_kind": "counts", "topic": "overview"},
        )

    # Overdue ----------------------------------------------------------------
    if _OVERDUE_RE.search(q):
        if not tasks["overdue"]:
            # Nothing is late — still show what is due today / high priority so the answer is useful.
            lines = ["Nothing is overdue — your deadlines are under control."]
            if tasks["due_today"]:
                lines += ["", f"**Due today ({c['due_today']})**", format_task_list(tasks["due_today"][:5], empty="")]
            if tasks["high_priority"]:
                lines += ["", f"**High priority ({c['high_priority_p0_p1']})**", format_task_list(tasks["high_priority"][:5], empty="")]
            # Still only the opening line, so there was nothing due today or high priority to add.
            if len(lines) == 1 and tasks["top_ranked"]:
                lines += ["", "**Next up**", format_task_list(tasks["top_ranked"][:5], empty="")]
            return "\n".join(lines), {"answer_kind": "list", "topic": "overdue"}
        return (
            f"You have **{_plural(c['overdue'], 'overdue task')}**:\n\n" + format_task_list(tasks["overdue"], empty=""),
            {"answer_kind": "list", "topic": "overdue"},
        )

    # Completed / finished -----------------------------------------------------
    if _COMPLETED_RE.search(q):
        if re.search(r"\b(week|7 days)\b", q):
            items = [t for t in tasks["recently_completed"] if t.get("status") == "completed"]
            if not items:
                return f"You have completed **{_plural(c['completed_last_7_days'], 'task')}** in the last 7 days.", {"answer_kind": "list", "topic": "completed_week"}
            return (
                f"You completed **{_plural(c['completed_last_7_days'], 'task')}** in the last 7 days. Most recent:\n\n"
                + format_task_list(items, empty=""),
                {"answer_kind": "list", "topic": "completed_week"},
            )
        if tasks["recently_completed"]:
            today_n = c["completed_today"]
            return (
                f"You finished **{_plural(today_n, 'task')}** today ({c['completed_last_7_days']} in the last 7 days). Recently completed:\n\n"
                + format_task_list(tasks["recently_completed"], empty=""),
                {"answer_kind": "list", "topic": "completed"},
            )
        return f"You have not completed any tasks yet in the last 7 days. {counts_line(context)}", {"answer_kind": "list", "topic": "completed"}

    # Today ---------------------------------------------------------------------
    # "today and tomorrow" mentions both, so it is left to the Upcoming section.
    if _TODAY_RE.search(q) and not _UPCOMING_RE.search(q):
        lines: list[str] = []
        if tasks["due_today"]:
            lines.append(f"**Due today ({c['due_today']})**\n" + format_task_list(tasks["due_today"], empty=""))
        else:
            lines.append("Nothing is due today.")
        if tasks["overdue"]:
            lines.append(f"\n**Overdue ({c['overdue']})**\n" + format_task_list(tasks["overdue"][:5], empty=""))
        if not tasks["due_today"] and not tasks["overdue"] and tasks["high_priority"]:
            lines.append("\n**High priority (no date yet)**\n" + format_task_list(tasks["high_priority"][:4], empty=""))
        return "\n".join(lines), {"answer_kind": "list", "topic": "today"}

    # High priority ---------------------------------------------------------------
    # A broad question ("summary of my priorities") gets the full overview instead.
    if _HIGH_RE.search(q) and not _SUMMARY_RE.search(q):
        if not tasks["high_priority"]:
            return "No P0 or P1 tasks are open right now. " + counts_line(context), {"answer_kind": "list", "topic": "high_priority"}
        return (
            f"**High-priority tasks ({c['high_priority_p0_p1']})**\n" + format_task_list(tasks["high_priority"], empty=""),
            {"answer_kind": "list", "topic": "high_priority"},
        )

    # Upcoming ----------------------------------------------------------------------
    if _UPCOMING_RE.search(q):
        if not tasks["upcoming"]:
            return "Nothing is scheduled beyond today.", {"answer_kind": "list", "topic": "upcoming"}
        return (
            f"**Upcoming ({c['upcoming']})**\n" + format_task_list(tasks["upcoming"], empty=""),
            {"answer_kind": "list", "topic": "upcoming"},
        )

    # Inbox ---------------------------------------------------------------------------
    if _INBOX_RE.search(q) or (_INBOX_NO_DUE_RE.search(q)):
        if not tasks["inbox"]:
            return "Your inbox is clear — every open task has a date.", {"answer_kind": "list", "topic": "inbox"}
        return (
            f"**Tasks without a due date ({c['inbox_no_due']})**\n" + format_task_list(tasks["inbox"], empty=""),
            {"answer_kind": "list", "topic": "inbox"},
        )

    # Overview ---------------------------------------------------------------------------
    if _SUMMARY_RE.search(q):
        return build_overview(context), {"answer_kind": "overview", "topic": "summary"}

    # All tasks ---------------------------------------------------------------------------
    if _ALL_RE.search(q) or re.match(r"^\s*(list|show)\b", q, re.I):
        if not tasks["top_ranked"]:
            return "You have no active tasks yet.", {"answer_kind": "list", "topic": "all"}
        return (
            f"**Open tasks ({c['active']})**\n" + format_task_list(tasks["top_ranked"], empty=""),
            {"answer_kind": "list", "topic": "all"},
        )

    # Semantic / keyword matches -----------------------------------------------------------
    # Needs a search-like word, because the search also returns tasks that are only loosely related.
    matches = context.get("search_matches") or []
    if matches and len(q.split()) > 1 and re.search(r"\b(find|search|look for|anything|related|about|tasks?)\b", q, re.I):
        lines = []
        for i, m in enumerate(matches, 1):
            status = "done" if m["status"] == "completed" else "open"
            lines.append(f"{i}. **{m['title']}** — {status}, P{int(m['priority'])}")
        return "Closest matches in your tasks:\n" + "\n".join(lines), {"answer_kind": "search", "matches": matches}
    return None
