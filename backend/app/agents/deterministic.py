"""Deterministic natural-language task extraction.

This module is the always-available brain of TaskPilot: it splits multi-task sentences, parses
common deadline expressions and classifies tasks without any LLM. The AI pipeline uses the same
date parser and falls back to this module whenever providers fail.

Main entry points: ``extract_tasks_deterministic`` (whole message to draft tasks) and
``parse_due_expression`` (one phrase to a UTC time). Both are called from app/agents/pipeline.py.
Dates are worked out in the user's timezone and returned in UTC. Nothing here uses the database.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta, timezone

from app.core.timeutil import ensure_utc, get_zone
from app.models.task import Category
from app.services.classification import ClassificationResult, classify_text

_WORD_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15,
    "twenty": 20, "thirty": 30,
}
_WEEKDAYS = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
             "thursday": 3, "thu": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_WD_RE = r"(monday|mon|tuesday|tues|tue|wednesday|wed|thursday|thurs|thu|friday|fri|saturday|sat|sunday|sun)"
_TIME_TAIL = r"(?:\s*(?:at|by|before|around|@)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b)?"
# Verbs that can start a task. "and" splits a sentence only when one of these follows it, so
# "buy milk and eggs" stays one task but "buy milk and call mom" becomes two.
_TASK_VERBS = (
    "send|submit|follow up|follow-up|prepare|complete|finish|call|email|e-mail|pay|buy|book|schedule|review|"
    "reply|apply|update|fix|build|create|write|draft|plan|study|learn|research|clean|renew|check|ask|confirm|"
    "organize|register|order|cancel|read|watch|practice|ship|deploy|test|refactor|debug|meet|discuss|share|"
    "upload|download|backup|file|reserve|attend|join|make|do|get|start|set|finalize|polish|sign|remind me to|"
    "respond|chase|ping|review|print|pack|pay off|renew|return|drop off|pick up"
)
# Polite openings such as "remind me to". They are removed from the task title.
_PREFIX_RE = re.compile(
    r"^\s*(?:please\s+|also\s+|and\s+)*(?:remind me to|don'?t forget to|remember to|i need to|i have to|i must|i should|todo:?|task:?)\s+",
    re.I,
)
# Planning lead-ins ("Plan my day so I can …", "Plan my week to …", "Make me a plan to …") are framing,
# not part of the task title. Strip them so extracted goals read as real tasks.
_PLAN_LEAD_RE = re.compile(
    r"^\s*(?:(?:please|ok(?:ay)?|now|hey)[,\s]+)*"
    r"(?:(?:help me|help us)\s+)?"
    r"(?:plan|schedule|organi[sz]e|map out|outline|lay out)\s+(?:out\s+)?(?:my|our|the)\s+"
    r"(?:day|week|weekend|morning|afternoon|evening|next week|tomorrow|time|tasks|work)"
    r"(?:\s+(?:so\s+(?:that\s+)?i\s+can|so\s+i\s+can|to|for|around|toward|towards))?\s*[:,]?\s*",
    re.I,
)
_PLAN_MAKE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:make|create|build|draft|write|give me|come up with)\s+(?:me\s+)?(?:a|an)\s+"
    r"(?:plan|schedule|roadmap)\s+(?:for|to|around)?\s*[:,]?\s*",
    re.I,
)
_SPLIT_AND_RE = re.compile(rf"\s+and\s+(?=(?:please\s+)?(?:{_TASK_VERBS})\b)", re.I)
_HASHTAG_RE = re.compile(r"(?<!\w)#([a-zA-Z0-9_\-]{2,32})")
_HABIT_RE = re.compile(r"\b(?:every day|daily|each day|every weekday|every week|weekly|every month|monthly)\b", re.I)


# Result of the date parser. due_at is None when the text holds no date. phrase is the exact text that
# matched, so callers can remove it from the title. delta is set for "in/after N ..." phrases.
@dataclass
class DueInfo:
    due_at: datetime | None = None
    phrase: str = ""
    kind: str | None = None  # relative | after | absolute | time_only
    delta: timedelta | None = None
    has_time: bool = False


def _num(token: str) -> int | None:
    """Turn "3" or "three" into 3. Returns None for an unknown word."""
    token = token.strip().lower()
    if token.isdigit():
        return int(token)
    return _WORD_NUMBERS.get(token)


def _extract_time_parts(ampm: str | None, hour_s: str | None, minute_s: str | None) -> tuple[int, int] | None:
    """Convert matched time text to (hour, minute) on the 24-hour clock, or None if it is not a real time."""
    if hour_s is None:
        return None
    hour = int(hour_s)
    minute = int(minute_s) if minute_s else 0
    if ampm:
        ap = ampm.lower()
        if hour < 1 or hour > 12:
            return None
        if ap == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    elif hour > 23:
        return None
    if minute > 59:
        return None
    return hour, minute


def _time_tail(pattern_match: re.Match | None, text: str, pos: int) -> tuple[tuple[int, int] | None, str, bool]:
    """Look for an optional time expression ('at 3pm', 'by 14:30') right after a date phrase.

    Returns (time, matched text, found). ``pattern_match`` is not used."""
    # Only the next 40 characters: a time further away belongs to something else.
    tail = text[pos:pos + 40]
    m = re.match(r"^\s*(?:,?\s*)(?:at|by|before|around|@)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", tail, re.I)
    if m:
        parsed = _extract_time_parts(m.group(3), m.group(1), m.group(2))
        if parsed:
            return parsed, tail[:m.end()], True
    # Without "at" or "by", am/pm is required. Otherwise any number after a date would be read as a time.
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", tail, re.I)
    if m:
        parsed = _extract_time_parts(m.group(3), m.group(1), m.group(2))
        if parsed:
            return parsed, tail[:m.end()], True
    return None, "", False


def parse_due_expression(text: str, now: datetime, tz_name: str = "UTC") -> DueInfo:
    """Parse common English deadline expressions into an aware UTC datetime.

    Deadlines are only produced when the text actually contains a date/time expression; nothing
    is invented here. An empty ``DueInfo`` means no date was found.

    The patterns are tried in order and the first match wins. "Tomorrow" and "Friday" mean the user's
    local day, so ``tz_name`` matters. Most dates without a time get 09:00 local.
    """
    now = ensure_utc(now) or datetime.now(timezone.utc)
    assert now is not None
    tz = get_zone(tz_name)
    local = now.astimezone(tz)
    low = text.lower()

    def finish(when_local: datetime, phrase: str, kind: str, delta: timedelta | None = None, has_time: bool = False) -> DueInfo:
        return DueInfo(due_at=when_local.astimezone(timezone.utc), phrase=phrase, kind=kind, delta=delta, has_time=has_time)

    # 1. "after N days/weeks/months" (often paired with a dependency)
    m = re.search(r"\b(?:after|within)\s+(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fourteen|fifteen|twenty|thirty)\s+(day|week|month)s?\b", low)
    if m:
        n = _num(m.group(1)) or 1
        unit = m.group(2)
        # A month counts as 30 days here.
        delta = timedelta(days=n) if unit == "day" else (timedelta(weeks=n) if unit == "week" else timedelta(days=30 * n))
        return finish(local + delta, m.group(0), "after", delta, has_time=False)

    # 2. "in N minutes/hours/days/weeks"
    m = re.search(r"\bin\s+(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fourteen|fifteen|thirty)\s+(minute|min|hour|hr|day|week)s?\b", low)
    if m:
        n = _num(m.group(1)) or 1
        unit = m.group(2)
        if unit in ("minute", "min"):
            delta = timedelta(minutes=n)
        elif unit in ("hour", "hr"):
            delta = timedelta(hours=n)
        elif unit == "day":
            delta = timedelta(days=n)
        else:
            delta = timedelta(weeks=n)
        return finish(local + delta, m.group(0), "relative", delta)

    # 3. Weekday with optional time: "next friday at 3pm", "by monday"
    m = re.search(rf"\b(?:(next|this|on|by|before|coming)\s+)?{_WD_RE}\b", low)
    if m:
        prefix = (m.group(1) or "").lower()
        target_wd = _WEEKDAYS[m.group(2)]
        delta_days = (target_wd - local.weekday()) % 7
        # A weekday is always in the future: the name of today means the same day next week.
        # "next friday" and "friday" give the same date.
        if delta_days == 0:
            delta_days = 7
        base_date = local.date() + timedelta(days=delta_days)
        time_parts, tail, has_time = _time_tail(None, text, m.end())
        hour, minute = time_parts if time_parts else (9, 0)
        when = datetime.combine(base_date, dtime(hour, minute), tzinfo=tz)
        if when <= local:
            when += timedelta(days=7)
        return finish(when, (text[m.start():m.end()] + tail), "absolute", has_time=has_time)

    # 4. Named dates: "Dec 30", "30 December 2026"
    m = re.search(rf"\b{_MONTH_RE}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(\d{{4}}))?\b", low)
    if m:
        month = _MONTHS[m.group(1)[:3]]
        day = int(m.group(2))
        year = int(m.group(3)) if m.group(3) else local.year
        time_parts, tail, has_time = _time_tail(None, text, m.end())
        hour, minute = time_parts if time_parts else (9, 0)
        try:
            when = datetime(year, month, day, hour, minute, tzinfo=tz)
        except ValueError:
            when = None
        if when is not None:
            # No year given and the date has passed: the user means next year.
            if m.group(3) is None and when < local - timedelta(minutes=1):
                try:
                    when = when.replace(year=year + 1)
                except ValueError:
                    # 29 February does not exist next year, so the past date stays.
                    pass
            return finish(when, text[m.start():m.end()] + tail, "absolute", has_time=has_time)

    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_RE}\.?(?:,?\s*(\d{{4}}))?\b", low)
    if m:
        month = _MONTHS[m.group(2)[:3]]
        day = int(m.group(1))
        year = int(m.group(3)) if m.group(3) else local.year
        time_parts, tail, has_time = _time_tail(None, text, m.end())
        hour, minute = time_parts if time_parts else (9, 0)
        try:
            when = datetime(year, month, day, hour, minute, tzinfo=tz)
        except ValueError:
            when = None
        if when is not None:
            if m.group(3) is None and when < local - timedelta(minutes=1):
                when = when.replace(year=year + 1)
            return finish(when, text[m.start():m.end()] + tail, "absolute", has_time=has_time)

    # 5. ISO dates (2026-12-31) and numeric dates (12/31, 12/31/2026)
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", low)
    if m:
        time_parts, tail, has_time = _time_tail(None, text, m.end())
        hour, minute = time_parts if time_parts else (9, 0)
        try:
            when = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), hour, minute, tzinfo=tz)
            return finish(when, text[m.start():m.end()] + tail, "absolute", has_time=has_time)
        except ValueError:
            pass

    # 12/31 is read month-first, unless the first number cannot be a month.
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", low)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
        if month > 12 and day <= 12:
            month, day = day, month  # day-first input such as 15/01/2027
        year_s = m.group(3)
        year = int(year_s) if year_s else local.year
        if year < 100:
            year += 2000
        time_parts, tail, has_time = _time_tail(None, text, m.end())
        hour, minute = time_parts if time_parts else (9, 0)
        try:
            when = datetime(year, month, day, hour, minute, tzinfo=tz)
            if not year_s and when < local - timedelta(minutes=1):
                when = when.replace(year=year + 1)
            return finish(when, text[m.start():m.end()] + tail, "absolute", has_time=has_time)
        except ValueError:
            pass

    # "day after tomorrow" must be tested before "tomorrow", which it contains.
    # 6. Relative day words
    for word, day_offset, default_hour in (
        ("day after tomorrow", 2, 9), ("tomorrow", 1, 9), ("today", 0, 18), ("tonight", 0, 21),
    ):
        m = re.search(rf"\b{word}\b", low)
        if m:
            time_parts, tail, has_time = _time_tail(None, text, m.end())
            if time_parts:
                hour, minute = time_parts
            else:
                hour = default_hour
                # After 18:00 the usual "today" deadline has passed, so use the end of the day.
                if word == "today" and local.hour >= 18:
                    hour = 23
                minute = 59 if (word == "today" and not has_time and local.hour >= 18) else 0
            when = datetime.combine(local.date() + timedelta(days=day_offset), dtime(hour, minute), tzinfo=tz)
            # The requested time is already over: move it later so the task is not overdue when created.
            if word in ("today", "tonight") and when <= local:
                if word == "today":
                    when = datetime.combine(local.date(), dtime(23, 59), tzinfo=tz)
                else:
                    when = local + timedelta(hours=2)
            return finish(when, text[m.start():m.end()] + tail, "relative", has_time=has_time)

    for word, hour in (("this morning", 11), ("this afternoon", 15), ("this evening", 19), ("end of day", 17), ("eod", 17)):
        m = re.search(rf"\b{word}\b", low)
        if m:
            time_parts, tail, has_time = _time_tail(None, text, m.end())
            h, mi = time_parts if time_parts else (hour, 0)
            when = datetime.combine(local.date(), dtime(h, mi), tzinfo=tz)
            if when <= local:
                when = datetime.combine(local.date(), dtime(23, 59), tzinfo=tz)
            return finish(when, text[m.start():m.end()] + tail, "absolute", has_time=has_time)

    m = re.search(r"\b(?:next week|in a week)\b", low)
    if m:
        when = datetime.combine(local.date() + timedelta(days=7), dtime(9, 0), tzinfo=tz)
        return finish(when, m.group(0), "relative", timedelta(days=7))
    m = re.search(r"\bnext month\b", low)
    if m:
        month_index = local.month - 1 + 1
        year = local.year + month_index // 12
        month = month_index % 12 + 1
        # Keep the day of the month, but limit it to the length of next month (31 Jan becomes 28 or 29 Feb).
        day = min(local.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
        when = datetime(year, month, day, 9, 0, tzinfo=tz)
        return finish(when, m.group(0), "relative")
    m = re.search(r"\bthis weekend\b", low)
    if m:
        # The coming Saturday. On a Saturday this gives the next one.
        days_ahead = (5 - local.weekday()) % 7 or 7
        when = datetime.combine(local.date() + timedelta(days=days_ahead), dtime(10, 0), tzinfo=tz)
        return finish(when, m.group(0), "absolute")

    # 7. Time-only: "at 5pm", "before 14:30"
    # am/pm or minutes are required, so "by 5" alone is not taken as a time.
    m = re.search(r"\b(?:at|by|before|around|@)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", low)
    if not m:
        m = re.search(r"\b(?:at|by|before|around|@)\s*(\d{1,2}):(\d{2})\b", low)
        if m:
            parsed = _extract_time_parts(None, m.group(1), m.group(2))
        else:
            parsed = None
    else:
        parsed = _extract_time_parts(m.group(3), m.group(1), m.group(2))
    if parsed:
        hour, minute = parsed
        when = datetime.combine(local.date(), dtime(hour, minute), tzinfo=tz)
        # That time has passed today, so it means tomorrow.
        if when <= local:
            when += timedelta(days=1)
        return finish(when, m.group(0), "time_only", has_time=True)

    return DueInfo()


def _clean_title(segment: str, phrase: str) -> str:
    """Make a title from a text segment: drop the date phrase, lead-in words and loose ends."""
    title = segment
    if phrase:
        # remove the exact phrase (case-insensitive) once
        title = re.sub(re.escape(phrase), " ", title, count=1, flags=re.I)
    title = _PLAN_LEAD_RE.sub("", title)
    title = _PLAN_MAKE_RE.sub("", title)
    title = _PREFIX_RE.sub("", title)
    title = re.sub(r"\s+", " ", title).strip()
    # Removing a date can leave its preposition at the end ("Send report by").
    title = re.sub(r"\s+(?:by|on|at|before|due|until|for)$", "", title, flags=re.I).strip()
    title = title.strip(" .,;:-–—")
    # Nothing is left after cleaning, so use the original words.
    if not title:
        title = segment.strip(" .,;:-–—")
    if title and title[0].islower():
        title = title[0].upper() + title[1:]
    return title[:200]


def _parse_estimate(segment: str) -> int | None:
    """Effort in minutes from text such as "for 2 hours" or "takes 30 min", or None."""
    m = re.search(r"\b(?:for|takes?|about|approx\.?)\s+(\d+(?:\.\d+)?)\s*(minutes?|mins?|m|hours?|hrs?|h)\b", segment, re.I)
    if not m:
        return None
    value = float(m.group(1))
    unit = m.group(2).lower()
    minutes = value * 60 if unit.startswith("h") else value
    if 1 <= minutes <= 100000:
        return int(round(minutes))
    return None


def split_task_text(text: str) -> list[str]:
    """Split a natural-language dump into independent task phrases."""
    text = (text or "").strip()
    if not text:
        return []
    # First split on lines, semicolons and bullets, then on commas and "then", then on "and" + verb.
    blocks = re.split(r"[\n;]+|(?:^|\s)[-*•]\s+", text)
    parts: list[str] = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        pieces = re.split(r",\s+|\s+then\s+|\s+and then\s+", block)
        for piece in pieces:
            piece = piece.strip()
            if not piece:
                continue
            segments = _SPLIT_AND_RE.split(piece)
            for seg in segments:
                seg = _PREFIX_RE.sub("", seg.strip()).strip()
                if len(seg) >= 2:
                    parts.append(seg)
    # Drop dangling connectors
    cleaned = [re.sub(r"^(?:and|also|plus)\s+", "", p, flags=re.I).strip() for p in parts]
    return [p for p in cleaned if len(p) >= 2]


def _detect_recurrence(segment: str) -> dict | None:
    """Repeat rule for phrases such as "every day" or "every 3 days", or None if the task does not repeat."""
    low = segment.lower()
    # "every weekday" goes first so that it is stored as Monday to Friday.
    if re.search(r"\bevery weekday\b", low):
        return {"freq": "weekdays", "interval": 1}
    if re.search(r"\b(?:every?\s?day|daily|each day)\b", low):  # also "everyday", "everday"
        return {"freq": "daily", "interval": 1}
    m = re.search(r"\bevery\s+(\d+)\s+days?\b", low)
    if m:
        return {"freq": "daily", "interval": max(1, int(m.group(1)))}
    if re.search(r"\b(?:every week|weekly)\b", low):
        return {"freq": "weekly", "interval": 1}
    if re.search(r"\b(?:every month|monthly)\b", low):
        return {"freq": "monthly", "interval": 1}
    return None


# "Remind me every day to stretch", "Learn DSA daily": the repeat is stored, so it leaves the title.
# "Daily" in front stays, as in "Daily standup notes".
_REPEAT_PHRASE_RE = re.compile(r"\b(?:every?\s?day|each day|every (?:weekday|week|month)|every \d+ days?)\b|\b(?:daily|weekly|monthly)\s*[.!]?\s*$", re.I)


def extract_tasks_deterministic(
    text: str,
    *,
    now: datetime,
    tz_name: str,
    categories: list[Category],
) -> list[dict]:
    """Extract task drafts without an LLM. Each draft contains a resolved Category object.

    Returns plain dicts, one per segment, and saves nothing. ``due_at`` is a datetime here; the pipeline
    converts it to text. ``depends_on_index`` points to an earlier draft in the same list."""
    now = ensure_utc(now) or datetime.now(timezone.utc)
    assert now is not None
    segments = split_task_text(text)
    drafts: list[dict] = []
    for idx, segment in enumerate(segments):
        due = parse_due_expression(segment, now, tz_name)
        tags = _HASHTAG_RE.findall(segment)
        recurrence = _detect_recurrence(segment)
        # The date and the repeat are stored in their own fields, so they leave the title.
        wording = re.sub(re.escape(due.phrase), " ", segment, count=1, flags=re.I) if due.phrase else segment
        if recurrence:
            wording = " ".join(_REPEAT_PHRASE_RE.sub(" ", wording).split()) or wording
        title = _clean_title(wording, "")
        title = _HASHTAG_RE.sub("", title)
        title = re.sub(r"\s+", " ", title).strip()
        if not title:
            title = _clean_title(segment, "")
        classification: ClassificationResult = classify_text(segment, categories)
        # "Follow up" or "chase" makes sense only after the task mentioned just before it.
        depends_on_index = None
        if idx > 0 and re.search(r"\b(follow[\s-]?up|follow up with|check in with|chase|ping)\b", segment, re.I):
            depends_on_index = idx - 1
        estimate = _parse_estimate(segment)
        due_at = due.due_at
        if due.kind == "after" and due.delta is not None:
            # Anchor "after N days" to the predecessor's due date when there is one in the future.
            base = now
            if depends_on_index is not None:
                prev_due = drafts[depends_on_index].get("due_at")
                if prev_due is not None and ensure_utc(prev_due) > now:  # type: ignore[operator]
                    base = ensure_utc(prev_due)  # type: ignore[assignment]
            due_at = (base + due.delta).astimezone(timezone.utc)  # type: ignore[operator]
        drafts.append(
            {
                "title": title,
                "description": None,
                "category": classification.category,
                "category_slug": classification.category.slug,
                "due_at": due_at,
                "due_phrase": due.phrase or None,
                "due_source": "user_text" if due_at else None,
                "depends_on_index": depends_on_index,
                "estimate_minutes": estimate,
                "tags": [t[:32] for t in tags][:8],
                "recurrence": recurrence,
                "priority_hint": None,
                "ai_priority_reason": None,
                "subtasks": [],
                "source_phrase": segment,
            }
        )
    return drafts
