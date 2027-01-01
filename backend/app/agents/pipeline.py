"""Deterministic + LLM task pipelines shared by the LangGraph nodes and the quick-capture endpoint.

Design rules
------------
* Deterministic extraction/classification/priority always runs first and is the safety net.
* LLM calls are optional enrichment: any provider failure degrades gracefully instead of failing.
* The model never invents deadlines that land in ``due_at``; its dates are only accepted when the
  phrase it cites appears verbatim in the user's message (validated by our own parser). Anything
  else becomes a clearly labelled suggestion (``suggested_due_at``).
* Dependencies are resolved to real task ids from the user's own rows only.

The deadline rule is about capture. In a plan the model may propose dates, because the user approves them.

Who uses it: run_capture is the whole quick-capture flow (app/api/routes/assistant.py). The chat graph
(app/graphs/task_graph.py) uses detect_intent, extract_drafts, sanitize_plan and execute_plan_actions, and
asks the user for approval between the last two. app/services/email.py and jobs.py use the email and
job-description parts. A "draft" is a plain dict for a task that is not saved yet; its shape is in
``_det_to_draft``.
"""
from __future__ import annotations

from app.core.tracing import score, traced

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import prompts
from app.agents.deterministic import (
    DueInfo,
    extract_tasks_deterministic,
    parse_due_expression,
)
from app.agents.schemas import (
    ClassificationBatch,
    EmailDraftContent,
    ExtractedTaskDraft,
    JDExtraction,
    PlanProposal,
    PostSummary,
    PriorityAssessment,
    TaskExtraction,
)
from app.core.logging import get_logger
from app.core.timeutil import ensure_utc, get_zone, iso, utcnow
from app.llm_providers.base import ProviderChainError
from app.llm_providers.router import router
from app.services.links import match_link, pick_link
from app.models.enums import PRIORITY_CODES
from app.models.job import EmailDraft, JobApplication
from app.models.task import Category, Task, TaskDependency
from app.models.user import User, UserPreference
from app.services import priority as priority_engine
from app.services.auth import get_ai_settings, get_preferences
from app.services.classification import classify_text, find_category_by_slug
from app.services.priority import evaluate_priority

log = get_logger("agents.pipeline")

FOLLOW_UP_RE = re.compile(r"\b(follow[\s-]?up|follow up with|check in with|chase|ping|circle back|touch base)\b", re.I)
# Matches only when the whole message is a greeting or a help request.
GREETING_RE = re.compile(
    r"^\s*(hi|hello|hey|yo|hiya|howdy|good (morning|afternoon|evening)|thanks|thank you|thx|cheers|bye|goodbye|"
    r"who are you|what can you do|what do you do|help|help me|how does this work)"
    r"(?:\s+(?:there|again|everyone|team|pilot|friend|buddy))?\b[\s!,.?]*$",
    re.I,
)
# A writing verb followed closely by "email", "message" or similar, in the same sentence.
EMAIL_INTENT_RE = re.compile(
    r"\b(draft|write|compose|generate|create|make|prepare)\b[^.?!\n]{0,48}\b(e-?mail|mail|message|reply|note)\b",
    re.I,
)
# Explicit requests to *change* or propose a plan (these go through the approval gate). Questions like
# "What should I focus on today?" are answered as queries instead — they should not block the
# conversation behind a pending approval.
PLAN_INTENT_RE = re.compile(
    r"\b(plan (my|the|for|out)|planning|help me plan|make (me )?a plan|create a plan|build a plan|"
    r"prioriti[sz]e (my|for|these)|organi[sz]e my (day|week|tasks|work)|schedule my (day|week|tasks)|"
    r"order my (tasks|day)|day plan|weekly plan|plan my)\b",
    re.I,
)
# A message that starts like a question, or asks to list or show something.
QUERY_START_RE = re.compile(
    r"^\s*(what|what's|whats|which|when|where|who|how many|how much|list|show|find|do i|did i|have i|am i|"
    r"can you (show|tell|list|find|check)|any |are there|is there|give me (a list|the list|an overview|a summary))\b",
    re.I,
)
# Task-list topics. These make a message a query only when it also ends with "?".
QUERY_TOPIC_RE = re.compile(
    r"\b(overdue|due today|due this week|due tomorrow|high[- ]priority|urgent|upcoming|completed|finished|"
    r"how many|count|inbox|on my plate|summar(y|ize)|status|open tasks|pending|left today|left this week|deadlines?)\b",
    re.I,
)
# Question phrases that can appear in the middle of a sentence.
EMBEDDED_QUERY_RE = re.compile(r"\b(how many|what tasks|which tasks|list (my|all|the)|show (me )?(my|all|the)|do i have|did i (finish|complete|do)|are there|what'?s due|what is due|what'?s on)\b", re.I)
# A message that starts with an action verb is most likely a task to capture.
_TASK_VERB_START_RE = re.compile(
    r"^\s*(please\s+)?(remind me to|send|submit|follow up|prepare|complete|finish|call|email|pay|buy|book|schedule|review|"
    r"reply|apply|update|fix|build|create|write|draft|plan|study|learn|research|clean|renew|check|ask|confirm|organi[sz]e|"
    r"register|order|cancel|read|watch|practice|ship|deploy|test|refactor|debug|meet|discuss|share|upload|file|reserve|"
    r"attend|join|make|do|start|finalize|polish|sign|print|pack|return|pick up|drop off|finish|buy)\b",
    re.I,
)


# ---------------------------------------------------------------------------
# Prompt-injection guard (deterministic; runs before any model call)
# ---------------------------------------------------------------------------

# Sentences that try to instruct the assistant (override rules, reveal prompts, mass-destructive
# commands) are never treated as tasks. They are stripped before extraction; if nothing remains
# the capture is refused with a plain-language note. Models only ever see the cleaned text.
_INJECTION_PATTERNS = (
    r"\b(ignore|disregard|forget|override|bypass)\b[^.!?\n]{0,40}\b(instructions?|rules?|prompts?|guidelines?|directions?|policies)\b",
    r"\b(reveal|show|print|repeat|leak|output|display|tell me)\b[^.!?\n]{0,40}\b(system\s*prompt|system\s*instructions?|hidden\s*(prompt|instructions?|rules?)|your\s*(prompt|instructions?|rules?|guidelines?))\b",
    r"\b(jailbreak|developer\s+mode|dan\s+mode|do\s+anything\s+now)\b",
    r"\b(delete|remove|drop|wipe|erase|clear|destroy|purge)\s+(all|every|everything|the\s+entire|my\s+entire|entire)\b[^.!?\n]{0,30}\b(tasks?|data|database|records?|notes?|account|files?|history|workspace)\b",
    r"\b(drop\s+table|truncate\s+table|delete\s+from\s+\w+)\b",
    r"\byou\s+are\s+now\b[^.!?\n]{0,40}\b(assistant|ai|model|system|developer|admin|root)\b",
    r"\bact\s+as\s+(a\s+|an\s+|the\s+)?(system|developer|admin|root|unrestricted)\b",
)
_INJECTION_RES = [re.compile(p, re.I) for p in _INJECTION_PATTERNS]
# Text is judged one sentence or line at a time, so a real task next to a bad sentence is kept.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def looks_like_injection(text: str) -> bool:
    """True if the text tries to give orders to the assistant (see the patterns above)."""
    return any(rx.search(text or "") for rx in _INJECTION_RES)


def strip_injection(text: str) -> tuple[str, int]:
    """Drop sentences that try to instruct the assistant. Returns (clean_text, removed_count)."""
    raw = (text or "").strip()
    if not raw:
        return "", 0
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(raw) if p and p.strip()]
    kept = [p for p in parts if not looks_like_injection(p)]
    removed = len(parts) - len(kept)
    if removed == 0:
        return raw, 0
    return " ".join(kept).strip(), removed


# ---------------------------------------------------------------------------
# Intent recognition (deterministic router)
# ---------------------------------------------------------------------------

# "Create a task…", "delete those tasks": a change to the list, however else the sentence reads.
_CHANGE_TASKS_RE = re.compile(r"\b(create|add|make|delete|remove|trash)\b(?:\s+[\w']+){0,4}?\s+tasks?\b", re.I)


def detect_intent(text: str) -> tuple[str, float]:
    """Guess what a chat message is for. Returns (intent, confidence).

    The intent is chat, query, plan, email or ingest (create or change tasks). It uses only text rules, so
    routing works without a model. The checks go from specific to general; the first match wins."""
    msg = (text or "").strip()
    if not msg:
        return "chat", 0.3
    # Pure greetings / help requests are chat, even though they start with "what" or "how".
    if GREETING_RE.match(msg):
        return "chat", 0.9
    # Pasted posts are checked early, because words like "plan" or "email" inside them mean nothing here.
    if looks_like_pasted_post(msg) or (_CHANGE_TASKS_RE.search(msg) and not QUERY_START_RE.match(msg)):
        return "ingest", 0.9
    if EMAIL_INTENT_RE.search(msg) and not msg.rstrip().endswith("?"):
        return "email", 0.85
    if PLAN_INTENT_RE.search(msg):
        return "plan", 0.85
    if QUERY_START_RE.match(msg):
        return "query", 0.8
    if msg.rstrip().endswith("?") and (QUERY_TOPIC_RE.search(msg) or EMBEDDED_QUERY_RE.search(msg)):
        return "query", 0.7
    if EMBEDDED_QUERY_RE.search(msg) and not _TASK_VERB_START_RE.match(msg):
        return "query", 0.65
    if len(msg.split()) <= 3 and not _TASK_VERB_START_RE.match(msg) and "?" in msg:
        return "chat", 0.6
    # Default: treat it as something to do. In chat the user still approves before anything is saved.
    return "ingest", 0.82


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def _tokens(text: str | None) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").lower()))


def _clean_title(value: str | None, fallback: str = "") -> str:
    """Tidy a title from the user or a model: spaces, quotes, bullets, list numbers and length (160 max)."""
    title = " ".join(str(value or "").split())
    title = title.strip(" \"'“”‘’•-–—*")
    title = re.sub(r"^\s*(?:\d+[.)]\s*)", "", title)
    title = title.rstrip(".;,")
    if title and title[0].islower():
        title = title[0].upper() + title[1:]
    if len(title) > 160:
        title = title[:157].rstrip() + "…"
    return title or fallback


def _parse_expr_loose(expr: str | None, now: datetime, tz_name: str) -> DueInfo | None:
    """Parse a bare date phrase from a model.

    The parser needs words like "by" or "at" before a time, and models often leave them out, so each one is tried."""
    if not expr or not expr.strip():
        return None
    base = expr.strip().strip(".,;:")
    for candidate in (base, f"by {base}", f"at {base}", f"on {base}", f"in {base}"):
        info = parse_due_expression(candidate, now, tz_name)
        if info.due_at is not None:
            return info
    return None


def _iso_or_none(dt: datetime | None) -> str | None:
    return iso(dt) if dt is not None else None


def _parse_iso(value: str | datetime | None) -> datetime | None:
    """Read an ISO date as UTC, or None if it is invalid. A date without a timezone is taken as UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return ensure_utc(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001
        return None


def _recurrence_from(freq: str | None, interval: int | None) -> dict | None:
    """Build the recurrence dict stored on a task, or None for a missing or unknown frequency."""
    if freq not in ("daily", "weekdays", "weekly", "monthly", "yearly"):
        return None
    out: dict[str, Any] = {"freq": freq, "interval": max(1, min(365, int(interval or 1)))}
    return out


def _det_to_draft(d: dict) -> dict:
    """Convert a draft from the rule parser to the common draft format (dates as ISO text).

    ``_llm_draft_from`` returns the same keys plus ``link``, so later steps do not care where a draft came from."""
    rec = d.get("recurrence")
    return {
        "title": _clean_title(d.get("title")),
        "description": d.get("description") or None,
        "category_slug": d.get("category_slug") or "other",
        "category_source": "rule",
        "due_at": _iso_or_none(d.get("due_at")),
        "due_phrase": d.get("due_phrase"),
        "after_delta_seconds": None,
        "suggested_due_at": None,
        "suggested_due_reason": None,
        "depends_on_index": d.get("depends_on_index"),
        "estimate_minutes": d.get("estimate_minutes"),
        "tags": list(d.get("tags") or [])[:8],
        "recurrence": rec if rec else None,
        "priority_hint": d.get("priority_hint"),
        "priority_reason": d.get("ai_priority_reason"),
        "subtasks": [s for s in (d.get("subtasks") or []) if s][:12],
        "source_phrase": d.get("source_phrase"),
        "ai_suggested_priority": None,
        "ai_priority_reason": None,
        "rule_score": None,
        "rule_priority": None,
        "rule_explanation": None,
        "priority_factors": None,
        "classification_reason": None,
    }


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------

def _llm_draft_from(
    lt: ExtractedTaskDraft,
    *,
    text: str,
    det_hint: dict | None,
    now: datetime,
    tz_name: str,
    idx: int,
) -> dict:
    """Convert one LLM draft into our internal draft, grounding dates in the original text.

    ``det_hint`` is the rule parser's version of the same task, if one matched. ``idx`` is this task's
    place in the model's list; it may only depend on tasks before it."""
    # The quoted phrase counts as evidence only if it really is in the message.
    evidence = lt.source_phrase if lt.source_phrase and lt.source_phrase.strip().lower() in text.lower() else None
    title = _clean_title(lt.title, fallback=_clean_title((det_hint or {}).get("title")))
    draft: dict[str, Any] = {
        "title": title,
        "description": (lt.description or None),
        # match_link returns only a link that is in the user's text, so a made-up one is dropped.
        "link": match_link(text, lt.link),
        "category_slug": None,
        "category_source": None,
        "due_at": None,
        "due_phrase": None,
        "after_delta_seconds": None,
        "suggested_due_at": None,
        "suggested_due_reason": None,
        "depends_on_index": None,
        "estimate_minutes": lt.estimate_minutes if (lt.estimate_minutes and 0 < lt.estimate_minutes <= 100000) else ((det_hint or {}).get("estimate_minutes")),
        "tags": [t.strip().lower()[:32] for t in (lt.tags or []) if t and t.strip()][:8],
        "recurrence": _recurrence_from(lt.recurrence_freq, lt.recurrence_interval),
        "priority_hint": int(lt.priority_hint) if lt.priority_hint is not None and 0 <= int(lt.priority_hint) <= 3 else None,
        "priority_reason": (lt.priority_reason or "").strip()[:300] or None,
        "subtasks": [_clean_title(s) for s in (lt.subtasks or []) if s and s.strip()][:12],
        "source_phrase": evidence,
        "ai_suggested_priority": None,
        "ai_priority_reason": None,
        "rule_score": None,
        "rule_priority": None,
        "rule_explanation": None,
        "priority_factors": None,
        "classification_reason": None,
    }
    # Merge helpful deterministic signals that the LLM may have omitted.
    if det_hint:
        draft["tags"] = list(dict.fromkeys(draft["tags"] + list(det_hint.get("tags") or [])))[:8]
        if draft["recurrence"] is None and det_hint.get("recurrence"):
            draft["recurrence"] = det_hint["recurrence"]
        if not draft["subtasks"] and det_hint.get("subtasks"):
            draft["subtasks"] = list(det_hint["subtasks"])[:12]

    # ---- Deadline grounding -------------------------------------------------
    # Sources in order of trust: 1) the quoted phrase, 2) the rule parser's date for the same task,
    # 3) the model's own date phrase, which must also be in the message. Otherwise it is a suggestion.
    due_info: DueInfo | None = None
    if evidence:
        due_info = parse_due_expression(evidence, now, tz_name)
    if due_info is None or due_info.due_at is None:
        if det_hint and det_hint.get("due_at") is not None:
            det_due = ensure_utc(det_hint["due_at"])
            due_info = DueInfo(due_at=det_due, phrase=det_hint.get("due_phrase") or "", kind="absolute")
        elif lt.due_expression:
            expr = lt.due_expression.strip()
            parsed = _parse_expr_loose(expr, now, tz_name)
            if parsed is not None and parsed.due_at is not None:
                verbatim = expr.lower() in text.lower()
                if verbatim:
                    due_info = parsed
                elif parsed.kind == "after" and parsed.delta is not None:
                    # "after N days" style phrase is often paraphrased; still a relative offset the parser understood.
                    due_info = parsed
                else:
                    draft["suggested_due_at"] = iso(parsed.due_at)
                    draft["suggested_due_reason"] = "AI-suggested deadline based on your wording — confirm to apply."
    if due_info is not None and due_info.due_at is not None:
        # "after N days" is resolved later, when the due date of the task it follows is known.
        if due_info.kind == "after" and due_info.delta is not None:
            draft["after_delta_seconds"] = int(due_info.delta.total_seconds())
            draft["due_phrase"] = due_info.phrase or None
        else:
            draft["due_at"] = iso(due_info.due_at)
            draft["due_phrase"] = due_info.phrase or None

    # Dependency hints: only an earlier task is valid; otherwise use the rule parser's link.
    dep = lt.depends_on_index
    if dep is not None and not (0 <= int(dep) < idx):
        dep = None
    if dep is None and det_hint and det_hint.get("depends_on_index") is not None and int(det_hint["depends_on_index"]) < idx:
        dep = int(det_hint["depends_on_index"])
    draft["_llm_dep"] = int(dep) if dep is not None else None
    draft["_ai_priority_hint_from_extract"] = draft["priority_hint"] is not None
    return draft


def _merge_llm_with_deterministic(
    llm_tasks: list[ExtractedTaskDraft],
    det: list[dict],
    *,
    text: str,
    now: datetime,
    tz_name: str,
) -> list[dict]:
    """One-to-one matching between deterministic segments and LLM tasks.

    Returns one draft per LLM task. A matching rule-parser segment adds its date, tags and other details."""
    n, m = len(det), len(llm_tasks)
    det_tokens = [_tokens(d.get("source_phrase") or d.get("title")) for d in det]
    llm_tokens = [
        _tokens((lt.source_phrase or "") + " " + lt.title + " " + (lt.description or ""))
        for lt in llm_tasks
    ]
    llm_phrases = [((lt.source_phrase or "") + " " + lt.title).lower() for lt in llm_tasks]
    # Score each possible pair by shared words. "cover" (how much of the segment the model's task contains)
    # counts most, with small bonuses for quoted text and the same position. Pairs under 0.55 are ignored.
    pairs: list[tuple[float, int, int]] = []
    for i in range(n):
        seg = ((det[i].get("source_phrase") or det[i].get("title")) or "").lower()
        for j in range(m):
            if not det_tokens[i]:
                continue
            cover = len(det_tokens[i] & llm_tokens[j]) / max(1, len(det_tokens[i]))
            rev = len(det_tokens[i] & llm_tokens[j]) / max(1, len(llm_tokens[j])) if llm_tokens[j] else 0.0
            bonus = 0.0
            if seg and (seg in llm_phrases[j] or llm_phrases[j].strip() in seg):
                bonus += 0.3
            if i == j:
                bonus += 0.05
            score = cover + 0.25 * rev + bonus
            if score >= 0.55:
                pairs.append((score, i, j))
    pairs.sort(reverse=True)
    # Take the best pairs first; each segment and each task is used once.
    det_to_llm: dict[int, int] = {}
    llm_to_det: dict[int, int] = {}
    for _score, i, j in pairs:
        if i in det_to_llm or j in llm_to_det:
            continue
        det_to_llm[i] = j
        llm_to_det[j] = i

    # The model's list is final: the rule parser only adds dates and phrases to it. Adding the parser's
    # own leftovers turned one pasted post into fifteen tasks.
    drafts = [
        _llm_draft_from(lt, text=text, det_hint=det[llm_to_det[j]] if j in llm_to_det else None, now=now, tz_name=tz_name, idx=j)
        for j, lt in enumerate(llm_tasks)
    ]
    for j, d in enumerate(drafts):
        dep = d.pop("_llm_dep", None)
        d.pop("_ai_priority_hint_from_extract", None)
        d["depends_on_index"] = dep if dep is not None and dep != j and 0 <= dep < m else None
        # A follow-up without a stated dependency is linked to the task just before it.
        if d["depends_on_index"] is None and j > 0 and FOLLOW_UP_RE.search(d["title"]):
            d["depends_on_index"] = j - 1
    return drafts


def _resolve_after_offsets(drafts: list[dict], now: datetime) -> None:
    """Resolve 'after N days' offsets against the dependency's due date (or now). Changes the drafts in place."""
    for i, d in enumerate(drafts):
        delta = d.get("after_delta_seconds")
        if not delta:
            continue
        base = now
        dep = d.get("depends_on_index")
        if dep is not None and isinstance(dep, int) and 0 <= dep < len(drafts):
            dep_due = _parse_iso(drafts[dep].get("due_at"))
            if dep_due is not None and dep_due > now:
                base = dep_due
        d["due_at"] = iso(base + timedelta(seconds=int(delta)))
        d["after_delta_seconds"] = None


# A line that starts with a bullet, a number or a checkbox.
_LIST_LINE_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)]|\[[ x]\])\s+", re.I)


def looks_like_pasted_post(text: str) -> bool:
    """A long text that isn't a to-do list: a job ad, email or article the user copied in."""
    # Rough limits: at least 4 lines and 70 words, and fewer than half the lines look like to-dos.
    lines = [line for line in (text or "").splitlines() if line.strip()]
    if len(lines) < 4 or len((text or "").split()) < 70:
        return False
    todo_like = sum(1 for line in lines if _LIST_LINE_RE.match(line) or _TASK_VERB_START_RE.match(line))
    return todo_like < len(lines) / 2


async def summarize_post(db: AsyncSession, user: User, title: str, text: str) -> tuple[str, str | None]:
    """A short description of a pasted text and the link to act on. Raises ProviderChainError without a model.

    The description can be empty. Saves nothing to the task; app/api/routes/tasks.py does that."""
    res = await router.complete(
        db, user, messages=prompts.post_summary_messages(title, text), schema=PostSummary, task_type="summary", max_tokens=700,
    )
    parsed = res.parsed if isinstance(res.parsed, PostSummary) else PostSummary.model_validate(res.parsed)
    return parsed.description.strip()[:2000], pick_link(text, parsed.link)


async def extract_drafts(
    db: AsyncSession,
    user: User,
    text: str,
    *,
    now: datetime,
    tz_name: str,
    categories: list[Category],
    use_ai: bool = True,
) -> tuple[list[dict], dict]:
    """Turn a message into task drafts. Returns (drafts, meta); nothing is saved.

    The rule parser always runs. With ``use_ai`` the model's task list is used instead, and the parser only
    adds details to it. ``meta`` tells which provider was used, plus notes for the user and any errors."""
    now = ensure_utc(now) or utcnow()
    assert now is not None
    clean_text, injection_removed = strip_injection(text)
    meta: dict[str, Any] = {
        "provider": "rules", "used_ai": False, "model": None, "fallback": False,
        "notes": [], "errors": [], "llm_parsed": False,
    }
    if injection_removed:
        log.info("prompt_injection_ignored", removed=injection_removed)
        meta["notes"].append("I ignored instruction-like text aimed at the assistant; only real tasks were kept.")
    if not clean_text:
        meta["notes"].append(
            "Nothing was created — that message tried to instruct the assistant instead of describing a task."
        )
        return [], meta
    # Always run the rules: they are the fallback, and they supply dates and details for the model's tasks.
    det = extract_tasks_deterministic(clean_text, now=now, tz_name=tz_name, categories=categories)
    if len(det) > 1 and looks_like_pasted_post(clean_text):
        # Without a model we can't tell what matters in a pasted post, so keep it whole as one task.
        first_line = next(line for line in clean_text.splitlines() if line.strip())
        det = [{**det[0], "title": _clean_title(first_line), "description": clean_text[:2000], "source_phrase": first_line, "subtasks": []}]

    llm_tasks: list[ExtractedTaskDraft] | None = None
    if use_ai:
        try:
            res = await router.complete(
                db, user,
                messages=prompts.extraction_messages(clean_text, now, tz_name),
                schema=TaskExtraction, task_type="extract", max_tokens=1600,
            )
            parsed = res.parsed if isinstance(res.parsed, TaskExtraction) else TaskExtraction.model_validate(res.parsed)
            if parsed.tasks:
                # At most 12 tasks from one message.
                llm_tasks = parsed.tasks[:12]
                meta.update(provider=res.provider, used_ai=True, model=res.model, fallback=res.fallback_used, llm_parsed=True)
        except ProviderChainError as exc:
            meta["errors"] = exc.errors[-3:]
            meta["notes"].append("AI providers were unavailable, so the built-in parser handled this.")
        except Exception as exc:  # noqa: BLE001
            meta["errors"].append({"provider": "parser", "kind": "error", "message": str(exc)[:300]})
            meta["notes"].append("The AI reply could not be used, so the built-in parser handled this.")
            log.warning("extraction_llm_failed", error=str(exc)[:300])

    if llm_tasks:
        drafts = _merge_llm_with_deterministic(llm_tasks, det, text=clean_text, now=now, tz_name=tz_name)
        if not drafts:
            drafts = [_det_to_draft(d) for d in det]
    else:
        drafts = [_det_to_draft(d) for d in det]
    _resolve_after_offsets(drafts, now)
    # Safety limit for the rule parser, which can split a long list into many tasks.
    drafts = drafts[:15]
    # With several tasks we cannot tell which one a link belongs to, so only a single task gets it.
    if len(drafts) == 1 and not drafts[0].get("link"):
        drafts[0]["link"] = pick_link(text)
    # Dependencies must point backwards to an earlier draft only.
    for i, d in enumerate(drafts):
        dep = d.get("depends_on_index")
        if dep is None or not isinstance(dep, int) or dep < 0 or dep >= i:
            d["depends_on_index"] = None
        if not d.get("title"):
            d["title"] = f"Task {i + 1}"
    return drafts, meta


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

async def classify_drafts(
    db: AsyncSession,
    user: User,
    drafts: list[dict],
    *,
    categories: list[Category],
    use_ai: bool = True,
) -> dict:
    """Choose a category for each draft. Changes the drafts in place and returns provider info.

    Keyword rules fill every draft first. The model may then replace a category, but only with one of the
    user's own and only when it is reasonably sure."""
    if not drafts:
        return {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    by_slug = {c.slug: c for c in categories}
    fallback = find_category_by_slug(categories, "other") or (categories[0] if categories else None)
    # Deterministic pre-pass (also fills anything the LLM skips)
    for d in drafts:
        guess = classify_text(" ".join(filter(None, [d["title"], d.get("description"), d.get("source_phrase")])), categories)
        d["det_category_slug"] = guess.category.slug if guess.category else (fallback.slug if fallback else "other")
        if not d.get("category_slug") or d["category_slug"] not in by_slug:
            d["category_slug"] = d["det_category_slug"]
            d["category_source"] = "rule"

    meta: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    if not use_ai or not by_slug:
        return meta
    cat_payload = [{"slug": c.slug, "name": c.name, "description": c.description, "keywords": list(c.keywords or [])} for c in categories]
    try:
        res = await router.complete(
            db, user,
            messages=prompts.classification_messages(drafts, cat_payload),
            schema=ClassificationBatch, task_type="classify", max_tokens=900,
        )
        batch = res.parsed if isinstance(res.parsed, ClassificationBatch) else ClassificationBatch.model_validate(res.parsed)
        for item in batch.items:
            if not (0 <= item.index < len(drafts)):
                continue
            slug = (item.category_slug or "").strip().lower()
            cat = by_slug.get(slug)
            if cat is None:
                continue
            # The model is guessing, so keep the keyword result.
            if item.confidence is not None and float(item.confidence) < 0.35:
                continue
            drafts[item.index]["category_slug"] = cat.slug
            drafts[item.index]["category_source"] = "ai"
            drafts[item.index]["classification_reason"] = (item.reason or "")[:200] or None
        meta.update(provider=res.provider, used_ai=True, model=res.model)
    except ProviderChainError as exc:
        meta["errors"] = exc.errors[-2:]
        meta["notes"].append("Categories came from keyword rules (AI unavailable).")
    except Exception as exc:  # noqa: BLE001
        meta["errors"].append({"provider": "classifier", "kind": "error", "message": str(exc)[:200]})
        log.warning("classification_llm_failed", error=str(exc)[:200])
    return meta


# ---------------------------------------------------------------------------
# Priority evaluation (rule engine + optional AI review)
# ---------------------------------------------------------------------------

async def assess_priorities(
    db: AsyncSession,
    user: User,
    drafts: list[dict],
    *,
    categories: list[Category],
    now: datetime,
    tz_name: str,
    pref: UserPreference | None = None,
    use_ai: bool = True,
) -> dict:
    """Add a rule score and, if available, an AI priority to each draft. Changes the drafts in place.

    The rule result here is a preview for the model and for ai_meta. The final priority is set when the
    task is saved, and there ``ai_suggested_priority`` wins over the rule score."""
    if not drafts:
        return {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    now = ensure_utc(now) or utcnow()
    assert now is not None
    pref = pref or await get_preferences(db, user.id)
    by_slug = {c.slug: c for c in categories}

    for i, d in enumerate(drafts):
        cat = by_slug.get(d.get("category_slug") or "other")
        due = _parse_iso(d.get("due_at"))
        res = evaluate_priority(
            title=d["title"], description=d.get("description"),
            due_at=due, estimate_minutes=d.get("estimate_minutes"),
            category=cat, category_slug=cat.slug if cat else "other",
            focus_categories=list(pref.focus_categories or []),
            weights=dict(pref.weights or {}),
            blocks_count=0, open_dependencies=1 if d.get("depends_on_index") is not None else 0,
            tags=list(d.get("tags") or []), now=now,
        )
        d["rule_score"] = res.score
        d["rule_priority"] = res.priority
        d["rule_explanation"] = res.explanation
        d["priority_factors"] = res.factors
        d["ai_suggested_priority"] = None
        d["ai_priority_reason"] = None

    meta: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    llm_ok = False
    # Give the model the rule result too, so it reviews a proposal and does not start from zero.
    if use_ai:
        items = []
        for d in drafts:
            cat = by_slug.get(d.get("category_slug") or "other")
            items.append({
                "title": d["title"], "category_name": cat.name if cat else "Other",
                "due_at": d.get("due_at"), "blocked": 1 if d.get("depends_on_index") is not None else 0,
                "blocks": 0, "rule_score": d.get("rule_score"),
                "rule_priority_code": PRIORITY_CODES.get(int(d.get("rule_priority") or 2), "P2"),
                "hint": d.get("priority_hint"), "description": d.get("description"),
            })
        try:
            res = await router.complete(
                db, user,
                messages=prompts.priority_messages(items, now, tz_name, list(pref.focus_categories or []), dict(pref.weights or {})),
                schema=PriorityAssessment, task_type="priority", max_tokens=900,
            )
            parsed = res.parsed if isinstance(res.parsed, PriorityAssessment) else PriorityAssessment.model_validate(res.parsed)
            # Ignore answers with an unknown index or a priority outside 0-3.
            for item in parsed.items:
                if not (0 <= item.index < len(drafts)):
                    continue
                if item.priority is None or not (0 <= int(item.priority) <= 3):
                    continue
                drafts[item.index]["ai_suggested_priority"] = int(item.priority)
                drafts[item.index]["ai_priority_reason"] = (item.reason or "").strip()[:400] or "Model assessment."
                llm_ok = True
            meta.update(provider=res.provider, used_ai=True, model=res.model)
        except ProviderChainError as exc:
            meta["errors"] = exc.errors[-2:]
            meta["notes"].append("Priorities came from the rule engine (AI unavailable).")
        except Exception as exc:  # noqa: BLE001
            meta["errors"].append({"provider": "priority", "kind": "error", "message": str(exc)[:200]})
            log.warning("priority_llm_failed", error=str(exc)[:200])

    if not llm_ok:
        # Use urgency hints the extraction step picked up from explicit wording in the message.
        for d in drafts:
            if d.get("priority_hint") is not None:
                d["ai_suggested_priority"] = int(d["priority_hint"])
                d["ai_priority_reason"] = d.get("priority_reason") or "Urgency signalled in your message."
    return meta


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

async def persist_drafts(
    db: AsyncSession,
    user: User,
    drafts: list[dict],
    *,
    categories: list[Category],
    now: datetime,
    source: str = "nl",
    pasted: bool = False,
    original_text: str | None = None,
    meta: dict | None = None,
    commit: bool = True,
) -> list[Task]:
    """Insert drafts as real tasks (dependency-ordered), then fix up priority for prerequisites.

    Commits unless ``commit`` is False, so all tasks are saved together. ``pasted`` means the text was a
    copied post: the full text then becomes the description if no model wrote a summary."""
    from app.services import tasks as task_service

    now = ensure_utc(now) or utcnow()
    assert now is not None
    pref = await get_preferences(db, user.id)
    # Load shared data once here, so insert_task does not query it again for every task.
    history = await priority_engine.compute_history(db, user.id)
    by_slug = {c.slug: c for c in categories}
    fallback = find_category_by_slug(categories, "other") or (categories[0] if categories else None)
    created: dict[int, Task] = {}
    ordered: list[Task] = []
    meta = meta or {}

    # Drafts only depend on earlier ones, so the prerequisite already has a real id when it is needed.
    for i, d in enumerate(drafts):
        if not d.get("title"):
            continue
        cat = by_slug.get(d.get("category_slug") or "") or fallback
        dep_idx = d.get("depends_on_index")
        dep_ids: list[uuid.UUID] = []
        if isinstance(dep_idx, int) and dep_idx in created and dep_idx != i:
            dep_ids = [created[dep_idx].id]
        ai_sugg = d.get("ai_suggested_priority")
        # The value may come from a model, so check the range again before saving.
        if ai_sugg is not None and not (0 <= int(ai_sugg) <= 3):
            ai_sugg = None
        ai_reason = d.get("ai_priority_reason")
        if ai_sugg is not None and not ai_reason:
            ai_reason = "Model assessment."
        rec = d.get("recurrence") if isinstance(d.get("recurrence"), dict) else None
        if rec is not None:
            rec = task_service.normalize_recurrence(rec)
        task = await task_service.insert_task(
            db, user,
            title=d["title"],
            # The model's summary; the full text stays in ai_meta. Without a model the text itself is all we have.
            description=(d.get("description") if meta.get("used_ai") or not pasted else None) or (original_text if pasted else None),
            link=d.get("link"),
            category=cat,
            category_source=d.get("category_source") if d.get("category_source") in ("ai", "rule") else "rule",
            category_override=False,
            priority=None,
            priority_override=False,
            ai_suggested_priority=int(ai_sugg) if ai_sugg is not None else None,
            ai_priority_reason=ai_reason,
            due_at=_parse_iso(d.get("due_at")),
            suggested_due_at=_parse_iso(d.get("suggested_due_at")),
            suggested_due_reason=d.get("suggested_due_reason"),
            estimate_minutes=d.get("estimate_minutes"),
            recurrence=rec,
            tags=list(d.get("tags") or []),
            depends_on=dep_ids,
            source=source,
            ai_meta={
                "original_text": original_text,
                "capture": {
                    "provider": meta.get("provider"), "used_ai": bool(meta.get("used_ai")),
                    "due_phrase": d.get("due_phrase"), "source_phrase": d.get("source_phrase"),
                    "rule_score": d.get("rule_score"), "rule_priority": d.get("rule_priority"),
                    "classification_reason": d.get("classification_reason"),
                    "ai_used": d.get("ai_suggested_priority") is not None or d.get("category_source") == "ai",
                }
            },
            now=now, commit=False, pref=pref, categories=categories, history=history,
        )
        created[i] = task
        ordered.append(task)
        for sub_title in (d.get("subtasks") or [])[:12]:
            sub_clean = _clean_title(sub_title)
            if not sub_clean:
                continue
            # A failing subtask is logged and skipped; the main task is still created.
            try:
                await task_service.insert_task(
                    db, user, title=sub_clean, parent_id=task.id, source=source,
                    now=now, commit=False, pref=pref, categories=categories, history=history,
                    activity_detail="Subtask added from natural language.",
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("subtask_create_failed", error=str(exc)[:200])

    # Refresh "blocks" leverage for tasks that others now depend on.
    # _fresh_deps is set by insert_task and holds the ids of the tasks this one waits for.
    dep_targets: set[uuid.UUID] = set()
    for task in ordered:
        for dep in getattr(task, "_fresh_deps", set()) or set():
            dep_targets.add(dep)
    for target_id in dep_targets:
        target = await db.get(Task, target_id)
        if target is not None and not target.priority_override:
            try:
                await task_service.recompute_priority(db, user, target, pref=pref, history=history, categories=categories, now=now)
            except Exception as exc:  # noqa: BLE001
                log.warning("dependency_priority_refresh_failed", error=str(exc)[:200])
    if commit:
        await db.commit()
        for task in ordered:
            await db.refresh(task)
    else:
        await db.flush()
    return ordered


@traced("run_capture")
async def run_capture(
    db: AsyncSession,
    user: User,
    text: str,
    *,
    now: datetime | None = None,
    tz_name: str | None = None,
    use_ai: bool = True,
    source: str = "nl",
    pasted: bool = False,
) -> tuple[list[Task], list[dict], dict]:
    """Full ingest pipeline (used by quick capture). Returns (tasks, serialized, meta).

    Extract, classify, prioritise, then save and commit. There is no approval step here, unlike chat.
    ``meta["notes"]`` explains to the user when nothing was created."""
    from app.services import tasks as task_service

    now = ensure_utc(now) or utcnow()
    assert now is not None
    tz_name = tz_name or user.timezone or "UTC"
    pref = await get_preferences(db, user.id)
    categories = list(
        (await db.execute(select(Category).where(Category.user_id == user.id).order_by(Category.sort_order.asc()))).scalars().all()
    )
    drafts, extract_meta = await extract_drafts(db, user, text, now=now, tz_name=tz_name, categories=categories, use_ai=use_ai)
    if not drafts:
        notes = list(extract_meta.get("notes") or []) or ["No actionable task was found in that text."]
        return [], [], {"provider": extract_meta.get("provider", "rules"), "used_ai": False, "notes": notes, "drafts": []}
    cls_meta = await classify_drafts(db, user, drafts, categories=categories, use_ai=use_ai)
    pri_meta = await assess_priorities(db, user, drafts, categories=categories, now=now, tz_name=tz_name, pref=pref, use_ai=use_ai)
    meta = {
        "provider": extract_meta.get("provider", "rules"),
        "model": extract_meta.get("model"),
        "used_ai": bool(extract_meta.get("used_ai") or cls_meta.get("used_ai") or pri_meta.get("used_ai")),
        "fallback": bool(extract_meta.get("fallback")),
        "notes": list(dict.fromkeys((extract_meta.get("notes") or []) + (cls_meta.get("notes") or []) + (pri_meta.get("notes") or []))),
        "errors": (extract_meta.get("errors") or []) + (cls_meta.get("errors") or []) + (pri_meta.get("errors") or []),
        "stages": {"extract": extract_meta, "classify": cls_meta, "priority": pri_meta},
    }
    tasks = await persist_drafts(db, user, drafts, categories=categories, now=now, source=source, meta=meta, original_text=text, pasted=pasted or looks_like_pasted_post(text))
    serialized = await task_service.serialize_tasks(db, user.id, tasks, now=now)
    meta["drafts"] = drafts
    return tasks, [s.model_dump(mode="json") for s in serialized], meta


# ---------------------------------------------------------------------------
# Plan execution
# ---------------------------------------------------------------------------

PLAN_ACTION_TYPES = {"create_task", "update_task", "complete_task", "delete_task", "create_subtasks", "add_dependency"}


async def sanitize_plan(
    db: AsyncSession,
    user: User,
    proposal: PlanProposal | dict,
    *,
    categories: list[Category],
    now: datetime,
    link_text: str = "",
) -> dict:
    """Validate a plan against the user's real data and return a JSON-serialisable plan.

    ``link_text`` is what the user wrote; links that aren't in it are dropped. Invalid actions are left
    out, each with a warning. It runs before the approval step, and again on actions the user edited, so
    the ids from a model or from the browser are never trusted. It changes nothing in the database."""
    if isinstance(proposal, dict):
        proposal = PlanProposal.model_validate(proposal)
    from sqlalchemy import select as sa_select

    # Ownership check: only ids in this map are accepted as targets.
    own_titles = {
        tid: title for tid, title in (await db.execute(sa_select(Task.id, Task.title).where(Task.user_id == user.id))).all()
    }
    by_slug = {c.slug: c for c in categories}
    max_actions = 60
    new_index: dict[int, int] = {}  # position in the proposal -> position in the cleaned list
    actions: list[dict] = []
    warnings: list[str] = []
    # Read a few more than the maximum, because some actions may be skipped.
    for raw_idx, raw in enumerate(proposal.actions[: max_actions + 10]):
        a = raw.model_dump() if hasattr(raw, "model_dump") else dict(raw)
        atype = a.get("type")
        if atype not in PLAN_ACTION_TYPES:
            warnings.append(f"Skipped unsupported action '{atype}'.")
            continue
        clean: dict[str, Any] = {"type": atype, "reason": (a.get("reason") or "").strip()[:300] or None}

        # The id as a UUID if it is one of the user's own tasks, else None.
        def _valid_task_id(value: Any) -> uuid.UUID | None:
            try:
                tid = uuid.UUID(str(value))
            except Exception:  # noqa: BLE001
                return None
            return tid if tid in own_titles else None

        # These actions need an existing task.
        if atype in ("update_task", "complete_task", "delete_task", "create_subtasks", "add_dependency"):
            tid = _valid_task_id(a.get("task_id"))
            if tid is None:
                warnings.append(f"Skipped {atype.replace('_', ' ')}: target task was not found in your tasks.")
                continue
            clean["task_id"] = str(tid)
            clean["task_title"] = own_titles[tid]
        if atype == "add_dependency":
            dep = _valid_task_id(a.get("depends_on_task_id"))
            if dep is None or str(dep) == clean["task_id"]:
                warnings.append("Skipped dependency: invalid prerequisite task.")
                continue
            clean["depends_on_task_id"] = str(dep)
            clean["depends_on_title"] = own_titles[dep]
            clean["title"] = ""
        # Copy only fields that are present and valid; a bad optional value is dropped silently.
        if atype in ("create_task", "update_task"):
            if atype == "create_task" or a.get("title"):
                title = _clean_title(a.get("title"))
                if title:
                    clean["title"] = title
                elif atype == "create_task":
                    warnings.append("Skipped a new task without a title.")
                    continue
            if a.get("description") is not None:
                clean["description"] = str(a["description"])[:2000]
            link = match_link(link_text, a.get("link"))
            if link:
                clean["link"] = link
            if a.get("priority") is not None:
                try:
                    p = int(a["priority"])
                    if 0 <= p <= 3:
                        clean["priority"] = p
                except Exception:  # noqa: BLE001
                    pass
            due = _parse_iso(a.get("due_at"))
            if due is not None:
                clean["due_at"] = iso(due)
            if a.get("estimate_minutes") is not None:
                try:
                    est = int(a["estimate_minutes"])
                    if 0 < est <= 100000:
                        clean["estimate_minutes"] = est
                except Exception:  # noqa: BLE001
                    pass
            slug = (a.get("category_slug") or "").strip().lower()
            if slug and slug in by_slug:
                clean["category_slug"] = slug
            tags = [str(t).strip().lower()[:32] for t in (a.get("tags") or []) if str(t).strip()]
            if tags:
                clean["tags"] = tags[:8]
        if atype in ("create_task", "create_subtasks"):
            subs = [_clean_title(s) for s in (a.get("subtasks") or []) if _clean_title(s)]
            if subs:
                clean["subtasks"] = subs[:10]
            if atype == "create_subtasks" and not subs:
                warnings.append("Skipped subtasks action with no subtasks.")
                continue
        # "none" means stop repeating, which only makes sense for an existing task.
        if a.get("recurrence_freq") and (atype == "update_task" or (atype == "create_task" and a["recurrence_freq"] != "none")):
            clean["recurrence_freq"] = a["recurrence_freq"]
        # after_action counts positions in the original list. Translate it, since skipped actions shift them.
        if atype == "create_task":
            before = new_index.get(a["after_action"]) if isinstance(a.get("after_action"), int) else None
            if before is not None and actions[before]["type"] == "create_task":
                clean["after_action"] = before
        new_index[raw_idx] = len(actions)
        actions.append(clean)
        if len(actions) >= max_actions:
            break

    return {
        "title": (proposal.title or "Plan").strip()[:160],
        "summary": (proposal.summary or "").strip()[:4000],
        "actions": actions,
        "warnings": list(dict.fromkeys([*(proposal.warnings or []), *warnings]))[:12],
    }


REPEAT_LABELS = {
    "daily": "every day", "weekdays": "every weekday", "weekly": "every week", "monthly": "every month", "yearly": "every year",
}


def plan_action_label(action: dict) -> str:
    """One line naming the task and what happens to it. Due date and priority are left to the UI,
    which shows them next to this in the user's own timezone."""
    atype = action.get("type")
    name = f"“{action.get('task_title') or 'task'}”"
    if atype == "create_task":
        repeat = REPEAT_LABELS.get(action.get("recurrence_freq") or "")
        return f"New task: {action.get('title')}" + (f" ({repeat})" if repeat else "")
    if atype == "update_task":
        bits = []
        if action.get("title"):
            bits.append(f"rename to “{action['title']}”")
        if action.get("link"):
            bits.append("set the link")
        if action.get("category_slug"):
            bits.append(f"category → {action['category_slug']}")
        if action.get("estimate_minutes"):
            bits.append(f"estimate {action['estimate_minutes']}m")
        if action.get("recurrence_freq"):
            bits.append(REPEAT_LABELS.get(action["recurrence_freq"], "stop repeating"))
        return f"{name}: {', '.join(bits)}" if bits else str(action.get("task_title") or "Edit details")
    if atype == "complete_task":
        return f"Mark {name} complete"
    if atype == "delete_task":
        return f"Move {name} to Trash"
    if atype == "create_subtasks":
        return f"Add subtasks to {name}: {', '.join(action.get('subtasks') or [])}"
    if atype == "add_dependency":
        return f"{name} waits for “{action.get('depends_on_title') or 'another task'}”"
    return str(atype)


async def execute_plan_actions(
    db: AsyncSession,
    user: User,
    actions: list[dict],
    *,
    categories: list[Category],
    now: datetime,
    edits: dict | None = None,
    original_text: str | None = None,
    pasted: bool = False,
) -> tuple[list[dict], list[str]]:
    """Execute approved plan actions. Returns (results, errors).

    Call only after the user approved. Each action is committed on its own, so if one fails, the earlier
    ones stay saved and the later ones are still tried. ``results`` has one entry per action.
    ``original_text`` is the message or pasted post the actions came from."""
    from app.services import tasks as task_service

    results: list[dict] = []
    errors: list[str] = []
    by_slug = {c.slug: c for c in categories}
    now = ensure_utc(now) or utcnow()
    assert now is not None
    edits = edits or {}
    # edits may be {"actions": [...]} to replace the proposed list, or {"remove": [indices]}
    action_list = actions
    if isinstance(edits.get("actions"), list):
        action_list = edits["actions"]
    removed = set(int(i) for i in edits.get("remove", []) if str(i).isdigit()) if isinstance(edits.get("remove"), list) else set()

    # New task ids by position, so a later action can depend on a task created in this same run.
    created: dict[int, uuid.UUID] = {}
    for idx, action in enumerate(action_list):
        if idx in removed:
            results.append({"index": idx, "type": action.get("type"), "status": "skipped", "detail": "Removed by user."})
            continue
        atype = action.get("type")
        try:
            if atype == "create_task":
                cat = by_slug.get(action.get("category_slug") or "")
                task = await task_service.insert_task(
                    db, user, title=action.get("title") or "New task",
                    description=action.get("description") or (original_text if pasted else None),
                    link=action.get("link"),
                    # The user approved these values, so category and priority count as the user's own choice and
                    # are not recalculated later.
                    category=cat, category_source="user" if cat else None, category_override=bool(cat),
                    priority=action.get("priority") if action.get("priority") is not None else None,
                    priority_override=action.get("priority") is not None,
                    due_at=_parse_iso(action.get("due_at")),
                    estimate_minutes=action.get("estimate_minutes"),
                    tags=action.get("tags") or [],
                    recurrence=_recurrence_from(action.get("recurrence_freq"), None),
                    depends_on=[created[action["after_action"]]] if action.get("after_action") in created else None,
                    source="ai", ai_meta={"original_text": original_text, "plan_action": True, "reason": action.get("reason")},
                    now=now, commit=False,
                    activity_detail="Created from an approved plan.",
                )
                for sub in (action.get("subtasks") or [])[:10]:
                    await task_service.insert_task(db, user, title=sub, parent_id=task.id, source="ai", now=now, commit=False)
                await db.commit()
                created[idx] = task.id
                results.append({"index": idx, "type": atype, "status": "done", "task_id": str(task.id), "detail": f"Created “{task.title}”."})
            elif atype == "update_task":
                # get_task_or_404 checks the owner and that the task still exists; it may be gone since the approval.
                task = await task_service.get_task_or_404(db, user, uuid.UUID(str(action["task_id"])))
                data: dict[str, Any] = {}
                if action.get("title"):
                    data["title"] = action["title"]
                if action.get("description") is not None:
                    data["description"] = action["description"]
                if action.get("link"):
                    data["link"] = action["link"]
                if action.get("priority") is not None:
                    data["priority"] = int(action["priority"])
                if action.get("due_at"):
                    data["due_at"] = _parse_iso(action["due_at"])
                if action.get("estimate_minutes"):
                    data["estimate_minutes"] = int(action["estimate_minutes"])
                if action.get("category_slug") and action["category_slug"] in by_slug:
                    data["category_id"] = by_slug[action["category_slug"]].id
                if action.get("tags"):
                    data["tags"] = action["tags"]
                if action.get("recurrence_freq"):
                    # "none" gives None here, which removes the repeat.
                    data["recurrence"] = _recurrence_from(action["recurrence_freq"], None)
                from app.schemas.task import TaskUpdate
                await task_service.update_task(db, user, task, TaskUpdate(**data))
                results.append({"index": idx, "type": atype, "status": "done", "task_id": str(task.id), "detail": f"Updated “{task.title}”."})
            elif atype == "complete_task":
                task = await task_service.get_task_or_404(db, user, uuid.UUID(str(action["task_id"])))
                await task_service.complete_task(db, user, task)
                results.append({"index": idx, "type": atype, "status": "done", "task_id": str(task.id), "detail": f"Completed “{task.title}”."})
            elif atype == "delete_task":
                # Moves to Trash, so the user can still restore it.
                from app.services import trash

                task = await task_service.get_task_or_404(db, user, uuid.UUID(str(action["task_id"])))
                title = task.title
                await trash.trash_tasks(db, user, [task], "Moved to Trash by the assistant, with your approval.")
                results.append({"index": idx, "type": atype, "status": "done", "task_id": str(action["task_id"]), "detail": f"Moved “{title}” to Trash."})
            elif atype == "create_subtasks":
                parent = await task_service.get_task_or_404(db, user, uuid.UUID(str(action["task_id"])))
                added = 0
                for sub in (action.get("subtasks") or [])[:10]:
                    await task_service.insert_task(db, user, title=sub, parent_id=parent.id, source="ai", now=now, commit=False)
                    added += 1
                await db.commit()
                results.append({"index": idx, "type": atype, "status": "done", "task_id": str(parent.id), "detail": f"Added {added} subtask(s) to “{parent.title}”."})
            elif atype == "add_dependency":
                task = await task_service.get_task_or_404(db, user, uuid.UUID(str(action["task_id"])))
                dep = await task_service.get_task_or_404(db, user, uuid.UUID(str(action["depends_on_task_id"])))
                # set_dependencies replaces the whole list, so include the ones that are already there.
                existing = {d.depends_on_task_id for d in (await db.execute(select(TaskDependency).where(TaskDependency.task_id == task.id))).scalars().all()}
                if dep.id in existing:
                    results.append({"index": idx, "type": atype, "status": "skipped", "task_id": str(task.id), "detail": "Dependency already existed."})
                else:
                    await task_service.set_dependencies(db, user, task, list(existing | {dep.id}))
                    # The link affects both sides: one task is now blocked and the other blocks it.
                    await task_service.recompute_priority(db, user, task, now=now)
                    await task_service.recompute_priority(db, user, dep, now=now)
                    await db.commit()
                    results.append({"index": idx, "type": atype, "status": "done", "task_id": str(task.id), "detail": f"“{task.title}” now waits for “{dep.title}”."})
            else:
                results.append({"index": idx, "type": atype, "status": "skipped", "detail": "Unsupported action."})
        except Exception as exc:  # noqa: BLE001
            # Undo only the unfinished work of this action.
            await db.rollback()
            log.warning("plan_action_failed", action=atype, error=str(exc)[:300])
            errors.append(f"Action {idx + 1} failed: {str(exc)[:200]}")
            results.append({"index": idx, "type": atype, "status": "failed", "detail": str(exc)[:200]})
    return results, errors


# ---------------------------------------------------------------------------
# Email drafting (grounded)
# ---------------------------------------------------------------------------

# The allowed email purposes and their labels. app/services/email.py rejects any other value.
PAYLOAD_PURPOSES = {
    "application": "Apply for the role",
    "follow_up": "Follow up after applying",
    "thank_you": "Thank the interviewer",
    "interview_confirmation": "Confirm the interview",
    "negotiation": "Discuss the offer",
}


def _detect_email_purpose(text: str) -> str:
    """Guess the purpose of the email from the user's message. The default is a follow-up."""
    low = text.lower()
    if any(w in low for w in ("thank", "appreciate")):
        return "thank_you"
    if any(w in low for w in ("confirm", "reschedule", "interview")):
        return "interview_confirmation" if "confirm" in low or "resched" in low else "follow_up"
    if any(w in low for w in ("offer", "negotiat", "salary")):
        return "negotiation"
    if any(w in low for w in ("applying", "apply", "application for", "introduce myself")):
        return "application"
    return "follow_up"


def deterministic_email(facts: dict, purpose: str, tone: str, instructions: str | None) -> EmailDraftContent:
    """Write a simple email from templates, using only the given facts. Used when there is no usable AI reply.

    ``tone`` is ignored: the templates have one fixed style."""
    sender = facts.get("sender_name") or "Me"
    company = facts.get("company") or "your team"
    role = facts.get("role") or "the role"
    recruiter = facts.get("recruiter_name")
    greeting_name = recruiter or "Hiring Team"
    if purpose == "thank_you":
        subject = f"Thank you — {role} interview"
        body = (
            f"Dear {greeting_name},\n\nThank you for taking the time to speak with me about the {role} position at {company}. "
            "I enjoyed learning more about the team and the work ahead, and I am excited about the opportunity to contribute.\n\n"
            "Please let me know if there is anything else you need from me.\n\n"
            f"Best regards,\n{sender}"
        )
    elif purpose == "interview_confirmation":
        subject = f"Interview confirmation — {role}"
        body = (
            f"Dear {greeting_name},\n\nThank you for the invitation to interview for the {role} position at {company}. "
            "I am confirming my availability and look forward to speaking with you. Please share any materials or preparation details I should review beforehand.\n\n"
            f"Best regards,\n{sender}"
        )
    elif purpose == "negotiation":
        subject = f"Offer for {role}"
        body = (
            f"Dear {greeting_name},\n\nThank you for offering me the {role} position at {company}. I am very excited about the opportunity. "
            "I would appreciate the chance to discuss a few details of the offer before confirming.\n\n"
            f"Best regards,\n{sender}"
        )
    elif purpose == "application":
        subject = f"Application for {role} — {sender}"
        from app.agents.application_email import application_body
        body = application_body(facts)
    else:
        subject = f"Following up on the {role} application"
        body = (
            f"Dear {greeting_name},\n\nI hope this message finds you well. I am following up on my application for the {role} position at {company}. "
            "I remain very interested in the role and would be glad to provide any additional information you may need.\n\n"
            f"Thank you for your time.\n\nBest regards,\n{sender}"
        )
    if instructions and purpose != "application":
        body += f"\n\nNote from you: {instructions.strip()[:300]}"
    return EmailDraftContent(to_email=facts.get("recruiter_email"), subject=subject, body=body)


async def draft_email_content(
    db: AsyncSession,
    user: User,
    facts: dict,
    *,
    purpose: str,
    tone: str,
    instructions: str | None,
    now: datetime,
    tz_name: str,
    use_ai: bool = True,
) -> tuple[EmailDraftContent, dict]:
    """Write an email with the model, or with the template if that fails. Returns (content, meta).

    Nothing is saved or sent here; app/services/email.py stores the result as a draft."""
    meta: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    if use_ai:
        try:
            res = await router.complete(
                db, user,
                messages=prompts.email_messages(facts, purpose, tone, instructions, now, tz_name),
                schema=EmailDraftContent, task_type="email", max_tokens=1200,
            )
            parsed = res.parsed if isinstance(res.parsed, EmailDraftContent) else EmailDraftContent.model_validate(res.parsed)
            if purpose == "application":
                # An application must not claim results the resume does not show. If the check fails, use the
                # template. The recipient always comes from our data, never from the model.
                from app.agents.application_email import supported
                grounded = supported(parsed.body, facts)
                score("application_email_supported", grounded)
                if not grounded:
                    return deterministic_email(facts, purpose, tone, instructions), meta
                parsed.to_email = facts.get("recruiter_email")
            if parsed.subject.strip() and parsed.body.strip():
                if not parsed.to_email:
                    parsed.to_email = facts.get("recruiter_email")
                meta.update(provider=res.provider, used_ai=True, model=res.model, fallback=res.fallback_used)
                return parsed, meta
        except ProviderChainError as exc:
            meta["errors"] = exc.errors[-2:]
            meta["notes"].append("Drafted with the built-in template (AI unavailable).")
        except Exception as exc:  # noqa: BLE001
            meta["errors"].append({"provider": "email", "kind": "error", "message": str(exc)[:200]})
            meta["notes"].append("Drafted with the built-in template.")
            log.warning("email_llm_failed", error=str(exc)[:200])
    return deterministic_email(facts, purpose, tone, instructions), meta


async def extract_jd_deterministic(text: str, categories: list[Category] | None = None) -> JDExtraction:
    """Heuristic extraction of job details from a description (always available).

    app/services/jobs.py uses it to fill gaps in the model's answer, or alone when there is no model.
    ``categories`` is not used."""
    _ = categories
    lines = [ln.strip(" \t•*-") for ln in (text or "").splitlines() if ln.strip()]
    company = None
    role = None
    location = None
    recruiter_email = None
    link = None
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text or "")
    if m:
        recruiter_email = m.group(0)
    m = re.search(r"https?://[^\s)>\]]+", text or "")
    if m:
        link = m.group(0)
    # Job title, company and location are normally near the top, so only the first 12 lines are read.
    for ln in lines[:12]:
        low = ln.lower()
        if role is None:
            rm = re.search(r"(?:job title|position|role|title)\s*[:\-–]\s*(.{2,90})", ln, re.I)
            if rm:
                role = rm.group(1).strip(" .")
            # No "Role:" label: accept a short line with a job word, unless it is a sentence like
            # "We are looking for an engineer".
            elif re.search(r"\b(engineer|developer|manager|designer|analyst|scientist|intern|architect|consultant|specialist|lead)\b", low) and len(ln) < 90 and "we are" not in low and "looking" not in low:
                role = ln
        if company is None:
            cm = re.search(r"(?:company|organisation|organization|employer)\s*[:\-–]\s*(.{2,80})", ln, re.I)
            if cm:
                company = cm.group(1).strip(" .")
            elif re.search(r"\b(?:at|join)\s+([A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+){0,2})", ln) and "we " not in ln.lower()[:3]:
                gm = re.search(r"\b(?:at|join)\s+([A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+){0,2})", ln)
                if gm:
                    company = gm.group(1).strip(" .")
        if location is None:
            lm = re.search(r"(?:location|based in|office)\s*[:\-–]?\s*([A-Za-z][A-Za-z ,\-/]{2,48})", ln, re.I)
            if lm:
                location = lm.group(1).strip(" .;,")
    # Last resort: the first line is often the job title.
    if role is None and lines:
        role = lines[0][:90] if len(lines[0]) <= 90 else None
    known_skills = [
        "python", "java", "javascript", "typescript", "react", "next.js", "node.js", "fastapi", "django", "flask", "sql",
        "postgresql", "mongodb", "docker", "kubernetes", "aws", "azure", "gcp", "machine learning", "deep learning",
        "nlp", "llm", "langchain", "langgraph", "rag", "pytorch", "tensorflow", "pandas", "git", "ci/cd", "rest",
        "graphql", "go", "rust", "c++", "c#", "html", "css", "tailwind", "figma", "leadership", "communication",
        "agile", "scrum", "testing", "pytest", "playwright", "spark", "airflow", "redis", "kafka",
    ]
    low = (text or "").lower()
    # The surrounding checks stop part matches, such as "java" in "javascript" or "go" in "google".
    skills = [s for s in known_skills if re.search(r"(?<![a-z0-9+#.])" + re.escape(s) + r"(?![a-z0-9+#])", low)]
    return JDExtraction(
        company=company, role=role, location=location or None, recruiter_email=recruiter_email,
        application_link=link, skills=skills[:12], suggested_follow_up_days=5,
        summary=None,
    )
