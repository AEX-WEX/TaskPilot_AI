"""TaskPilot's LangGraph workflow: one run per chat message.

Started and resumed by ``services/assistant.py``. Stateful graph with checkpoints, bounded loops
(single pass, recursion limit enforced) and a human-approval gate implemented with ``interrupt()``:

    intent_recognition → context_retrieval, then by intent:
      ├─ ingest → propose_changes → [human_approval] → execute_actions → respond
      ├─ query  → answer_query → respond
      ├─ plan   → task_planning → [human_approval] → execute_actions → respond
      ├─ email  → draft_email → respond
      └─ chat   → chat_respond → respond

[human_approval] pauses the run. It is skipped when there is nothing to change, and a rejected
proposal goes straight to respond. Key rule: tasks are only changed after the user approves.
If no AI model is available, every branch falls back to fixed rules.

Normal task editing in the UI never goes through the LLM: the REST endpoints call the task service directly.
"""
from __future__ import annotations

from app.core.tracing import score, traced

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select

from app.agents import answers, pipeline, prompts
from app.agents.schemas import ChangeRequest, PlanAction, PlanProposal
from app.core.logging import get_logger
from app.core.timeutil import ensure_utc, get_zone, iso
from app.graphs.checkpointer import get_checkpointer
from app.llm_providers.base import ProviderChainError
from app.llm_providers.router import router
from app.models.task import Category, Task
from app.services import email as email_service
from app.services.context import build_context
from app.services.links import pick_link

log = get_logger("graphs.task")


class AgentState(TypedDict, total=False):
    # Input of one turn, set by services/assistant.py.
    # ``now`` is the time the message was sent. It is saved, so "tomorrow" means the same after a late approval.
    message: str
    pasted_text: str | None
    timezone: str
    now: str
    # Results of the nodes. The service resets most of them on every new message.
    intent: str
    intent_confidence: float
    context: dict[str, Any]
    answer: str
    answer_meta: dict[str, Any]
    plan: dict[str, Any] | None
    approval_decision: dict[str, Any] | None
    execution: list[dict[str, Any]]
    response: str
    meta: dict[str, Any]
    # Last few chat messages, and the ids of tasks the user attached to this message (empty = none).
    history: list[dict[str, Any]]
    selected_task_ids: list[str]


# ---------------------------------------------------------------------------
# Node helpers
# ---------------------------------------------------------------------------

def _ctx(config) -> tuple[Any, Any]:
    """Database session and user of this request.

    They travel in the run config, not in the state, because the state is saved to the database
    between steps and a session cannot be saved.
    """
    conf = (config or {}).get("configurable", {})
    return conf["db"], conf["user"]


def _now(state: AgentState) -> datetime:
    raw = state.get("now")
    if raw:
        dt = pipeline._parse_iso(raw)
        if dt is not None:
            return dt
    return datetime.now(timezone.utc)


def _tz(state: AgentState, user: Any = None) -> str:
    """Timezone of the request, then the user's saved one, then UTC."""
    return state.get("timezone") or getattr(user, "timezone", None) or "UTC"


async def _categories(db, user_id) -> list[Category]:
    """The user's own categories, used to check category names in a proposal."""
    return list(
        (await db.execute(select(Category).where(Category.user_id == user_id).order_by(Category.sort_order.asc()))).scalars().all()
    )


def _with_stage(meta: dict | None, stage: str, stage_meta: dict) -> dict:
    """Return a copy of ``meta`` with the result of one stage merged in.

    The chat shows it under a reply: which provider answered, notes and errors. It returns a new
    dict because nodes should not change the state in place.
    """
    meta = dict(meta or {})
    meta["stages"] = {**(meta.get("stages") or {}), stage: stage_meta}
    # dict.fromkeys removes repeated notes and keeps their order.
    meta["notes"] = list(dict.fromkeys([*(meta.get("notes") or []), *(stage_meta.get("notes") or [])]))
    meta["errors"] = [*(meta.get("errors") or []), *(stage_meta.get("errors") or [])]
    if stage_meta.get("used_ai"):
        meta["used_ai"] = True
        meta["provider"] = stage_meta.get("provider") or meta.get("provider")
    if stage_meta.get("model"):
        meta["model"] = stage_meta["model"]
    return meta


def _fmt_local(value: str | datetime | None, tz_name: str) -> str | None:
    """Short local time such as "Mon 05 Jan, 14:00", or None when there is no valid date."""
    dt = pipeline._parse_iso(value)
    if dt is None:
        return None
    return dt.astimezone(get_zone(tz_name)).strftime("%a %d %b, %H:%M")


# ---------------------------------------------------------------------------
# Nodes: routing
# ---------------------------------------------------------------------------

# Used without AI when tasks are attached: does the message ask to change them, or is it only a question?
SELECTION_CHANGE_RE = re.compile(
    r"\b(plan|schedul\w*|reschedul\w*|move|postpone|push|delay|set|change|update|mark|complete|finish|close|"
    r"break|split|prioriti[sz]e|organi[sz]e|order|due|tag|rename)\b",
    re.I,
)


@traced("intent_recognition")
async def intent_recognition(state: AgentState) -> dict:
    """First node: sort the message into ingest, query, plan, email or chat with fixed rules (no AI call)."""
    intent, confidence = pipeline.detect_intent(state.get("message", ""))
    score("intent_confidence", confidence)
    return {"intent": intent, "intent_confidence": confidence}


# ---------------------------------------------------------------------------
# Nodes: context retrieval + query / chat
# ---------------------------------------------------------------------------

@traced("context_retrieval")
async def context_retrieval(state: AgentState, config) -> dict:
    """Load a snapshot of the user's tasks for the next node.

    When tasks are attached, only those are loaded and job applications are left out.
    """
    db, user = _ctx(config)
    context = await build_context(
        db, user, now=_now(state), query=state.get("message"), include_apps=not state.get("selected_task_ids"),
        only_task_ids=state.get("selected_task_ids"),
    )
    return {"context": context}


def route_context(state: AgentState) -> str:
    """Choose the next node from the intent. An unknown intent is handled as chat."""
    intent = state.get("intent") or "chat"
    return {
        "ingest": "propose_changes", "query": "answer_query", "plan": "task_planning", "email": "draft_email", "chat": "chat_respond",
    }.get(intent, "chat_respond")


@traced("answer_query")
async def answer_query(state: AgentState, config) -> dict:
    """Answer a question about the user's tasks. Reads only, changes nothing.

    Common questions are answered by rules from the data. Others go to the AI, and when that fails the
    user gets a plain overview instead of an error.
    """
    db, user = _ctx(config)
    context = state.get("context") or {}
    message = state.get("message", "")
    structured = answers.answer_structured_query(message, context)
    stage: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    # The rules found an exact answer, so no AI call is needed.
    if structured is not None:
        text, ameta = structured
        return {
            "answer": text,
            "answer_meta": {**ameta, "provider": "rules"},
            "meta": _with_stage(state.get("meta"), "answer", stage),
        }
    try:
        res = await router.complete(
            db, user,
            messages=prompts.query_synthesis_messages(message, context, _now(state), _tz(state, user)),
            task_type="query", max_tokens=700,
        )
        stage.update(provider=res.provider, used_ai=True, model=res.model)
        text = (res.text or "").strip() or answers.build_overview(context)
        return {
            "answer": text,
            "answer_meta": {"answer_kind": "synthesis", "provider": res.provider, "model": res.model, "fallback_used": res.fallback_used},
            "meta": _with_stage(state.get("meta"), "answer", stage),
        }
    except ProviderChainError as exc:
        # The last two errors are enough to explain the problem to the user.
        stage["errors"] = exc.errors[-2:]
        stage["notes"].append("Answered from your data with the built-in summary (AI unavailable).")
        return {
            "answer": answers.build_overview(context),
            "answer_meta": {"answer_kind": "overview", "provider": "rules"},
            "meta": _with_stage(state.get("meta"), "answer", stage),
        }
    except Exception as exc:  # noqa: BLE001
        log.warning("query_synthesis_failed", error=str(exc)[:300])
        stage["errors"].append({"provider": "answer", "kind": "error", "message": str(exc)[:200]})
        return {
            "answer": answers.build_overview(context),
            "answer_meta": {"answer_kind": "overview", "provider": "rules"},
            "meta": _with_stage(state.get("meta"), "answer", stage),
        }


def _chat_fallback(message: str, context: dict, user: Any) -> str:
    """Fixed replies for help, greetings, thanks and so on, used when no AI answer is available."""
    low = message.strip().lower()
    name = (getattr(user, "name", "") or "").split(" ")[0]
    if re.search(r"\b(help|what can you do|how does this work)\b", low):
        return (
            "Here's what I can do right now:\n\n"
            "- **Capture tasks** — “Send my resume to the recruiter tomorrow at 5pm, follow up with HR after three days”\n"
            "- **Answer questions about your tasks** — “What's overdue?”, “How many tasks did I finish today?”\n"
            "- **Plan with approval** — “Plan my day” (you approve every change before it runs)\n"
            "- **Draft emails** — “Draft a follow-up email to the recruiter at Acme” (nothing is sent without your explicit approval)\n\n"
            "AI providers are offline right now, so capture, answers, planning and drafts use the built-in rules engine."
        )
    if re.match(r"^\s*(hi|hello|hey|yo|hiya|howdy|good (morning|afternoon|evening))\b", low):
        return (
            f"Hi {name or 'there'}! I'm your TaskPilot copilot. Tell me what needs doing in plain language and I'll turn it "
            "into prioritised tasks — or ask me what's on your plate."
        )
    if re.match(r"^\s*(thanks|thank you|thx|cheers)\b", low):
        return "Anytime. Want me to show what's next on your list?"
    if re.match(r"^\s*(bye|goodbye)\b", low):
        return "See you soon — your tasks are saved and reminders keep running."
    if re.match(r"^\s*(who are you|what are you)\b", low):
        return (
            "I'm TaskPilot's copilot. I turn natural language into structured, prioritised tasks, plan with your approval, "
            "answer questions from your own task database, and draft emails for you to review."
        )
    return (
        "I'm in offline rules mode at the moment, so I can't chat freely — but I can still capture tasks, answer questions "
        "about your task list, build a plan for your approval, and draft emails. Try “Plan my day” or “What's overdue?”"
    )


@traced("chat_respond")
async def chat_respond(state: AgentState, config) -> dict:
    """General conversation. Greetings get a fixed reply; the rest goes to the AI, with a fixed fallback."""
    db, user = _ctx(config)
    message = state.get("message", "")
    context = state.get("context") or {}
    stage: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    # A simple "hi" does not need a slow model call.
    low = message.strip().lower()
    if pipeline.GREETING_RE.match(low) or re.match(r"^\s*(hi|hello|hey|yo|hiya|howdy|good (morning|afternoon|evening))\b", low):
        return {
            "answer": _chat_fallback(message, context, user),
            "answer_meta": {"answer_kind": "chat", "provider": "rules"},
            "meta": _with_stage(state.get("meta"), "chat", stage),
        }
    history = (state.get("history") or []) if isinstance(state.get("history"), list) else []
    try:
        res = await router.complete(
            db, user,
            messages=prompts.chat_messages(message, context, history, _now(state), _tz(state, user)),
            task_type="chat", max_tokens=700,
        )
        stage.update(provider=res.provider, used_ai=True, model=res.model)
        text = (res.text or "").strip() or _chat_fallback(message, context, user)
        return {
            "answer": text,
            "answer_meta": {"answer_kind": "chat", "provider": res.provider, "model": res.model, "fallback_used": res.fallback_used},
            "meta": _with_stage(state.get("meta"), "chat", stage),
        }
    except ProviderChainError as exc:
        stage["errors"] = exc.errors[-2:]
        stage["notes"].append("Replied with the built-in assistant (AI unavailable).")
    except Exception as exc:  # noqa: BLE001
        log.warning("chat_llm_failed", error=str(exc)[:300])
        stage["errors"].append({"provider": "chat", "kind": "error", "message": str(exc)[:200]})
    return {
        "answer": _chat_fallback(message, context, user),
        "answer_meta": {"answer_kind": "chat", "provider": "rules"},
        "meta": _with_stage(state.get("meta"), "chat", stage),
    }


# ---------------------------------------------------------------------------
# Nodes: plan branch (with human approval)
# ---------------------------------------------------------------------------

def _next_slots(now: datetime, tz_name: str, count: int) -> list[datetime]:
    """Return ``count`` sensible 1-hour work slots starting soon, in UTC.

    Slots begin at the next half hour, stay inside the local workday (09:00–21:00) and roll to
    09:00 the next day once the evening is full.
    """
    zone = get_zone(tz_name)
    local = now.astimezone(zone)
    start = local.replace(second=0, microsecond=0)
    if start.minute == 0:
        start = start + timedelta(minutes=30)
    elif start.minute <= 30:
        start = start.replace(minute=30)
    else:
        start = (start + timedelta(hours=1)).replace(minute=0)
    if start.hour < 9:
        start = start.replace(hour=9, minute=0)
    slots: list[datetime] = []
    cursor = start
    for _ in range(count):
        if cursor.hour >= 21 or (cursor.hour == 20 and cursor.minute > 0):
            cursor = (cursor + timedelta(days=1)).replace(hour=9, minute=0)
        slots.append(cursor.astimezone(timezone.utc))
        cursor = cursor + timedelta(hours=1)
    return slots


def deterministic_plan(context: dict, now: datetime, tz_name: str) -> PlanProposal:
    """Build a plan with fixed rules, for when the AI is not available. Nothing is saved here."""
    counts = context.get("counts") or {}
    tasks = context.get("tasks") or {}
    actions: list[PlanAction] = []
    planned_ids: set[str] = set()
    selected = bool(context.get("selected_tasks"))  # plan everything the user picked
    # 1. Turn suggested deadlines into real ones.
    for t in (tasks.get("with_suggested_due") or [])[:5]:
        if t.get("suggested_due_at") and not t.get("due_at"):
            actions.append(
                PlanAction(
                    type="update_task", task_id=t["id"], due_at=t["suggested_due_at"],
                    reason="Accept the suggested deadline so this high-priority task gets a concrete slot.",
                )
            )
            planned_ids.add(t["id"])

    # 2. Look for tasks without a date.
    top = tasks.get("top_ranked") or []
    # Give the most important undated tasks a concrete time slot today so the plan is actionable.
    # Without a selection only P0-P2 tasks count, at most three, so the plan stays realistic.
    undated = [
        t for t in top
        if not t.get("due_at") and not t.get("suggested_due_at") and t["id"] not in planned_ids
        and (selected or int(t.get("priority", 2)) <= 2)
    ][: len(top) if selected else 3]
    if undated:
        slots = _next_slots(now, tz_name, len(undated))
        for t, slot in zip(undated, slots):
            actions.append(
                PlanAction(
                    type="update_task", task_id=t["id"], due_at=iso(slot),
                    reason=(
                        f"Block a focus slot for this {t.get('priority_code', 'P2')} task so it gets a real "
                        "time today instead of drifting."
                    ),
                )
            )
            planned_ids.add(t["id"])

    # 3. Write the summary: focus order, overdue warning and what an approval would do.
    lines: list[str] = []
    if top:
        lines.append("Suggested focus order, based on priority scores and deadlines:")
        for i, t in enumerate(top[:6], 1):
            when = f" — due {t['due_local']}" if t.get("due_local") else (" — overdue" if t.get("is_overdue") else " — no date yet")
            lines.append(f"{i}. {t['title']} ({t['priority_code']}{when})")
    else:
        lines.append("You have no open tasks to plan around right now.")
    if counts.get("overdue"):
        lines.append("")
        lines.append(f"{counts['overdue']} task(s) are overdue — start there or reschedule them deliberately.")
    if actions:
        lines.append("")
        lines.append("Approving this plan applies the time-slot changes listed under actions. Nothing changes unless you approve.")
    else:
        lines.append("")
        lines.append("No task changes are proposed — this is a read-only focus order. Nothing will be modified.")
    title = "Plan for today" if counts.get("due_today") or counts.get("overdue") else "Focus plan"
    return PlanProposal(title=title, summary="\n".join(lines), actions=actions, warnings=[])


_TITLE_STOPWORDS = {
    "a", "an", "the", "to", "for", "of", "on", "in", "at", "by", "with", "and", "or", "my", "our", "me", "i",
    "is", "be", "do", "get", "some", "this", "that", "next", "up", "so", "can", "from", "into", "about",
}


def _title_tokens(title: str) -> set[str]:
    """Meaningful words of a title, for comparing titles."""
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return {w for w in words if len(w) > 1 and w not in _TITLE_STOPWORDS}


def _title_covered(candidate: str, existing: list[str]) -> bool:
    """True when an existing (or already-proposed) task already covers this goal."""
    cand = _title_tokens(candidate)
    if not cand:
        return True
    # First test: one title contains the other. Second test: they share enough meaningful words.
    cand_norm = " ".join(re.findall(r"[a-z0-9]+", candidate.lower()))
    for title in existing:
        if not title:
            continue
        other_norm = " ".join(re.findall(r"[a-z0-9]+", title.lower()))
        if cand_norm and (cand_norm in other_norm or other_norm in cand_norm):
            return True
        other = _title_tokens(title)
        if not other:
            continue
        shared = cand & other
        if len(shared) >= 2 or (len(shared) == 1 and len(cand) == 1):
            return True
    return False


async def _plan_goal_actions(
    db, user, message: str, context: dict, plan: dict, now: datetime, tz_name: str, cats,
) -> list[dict[str, Any]]:
    """Find goals named in a plan request ("...to learn Python and call the bank") and propose them as new tasks.

    Uses rules only. Goals that match an existing or already proposed task are skipped.
    """
    if not message.strip():
        return []
    try:
        drafts, _ = await pipeline.extract_drafts(
            db, user, message, now=now, tz_name=tz_name, categories=cats, use_ai=False,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("plan_goal_extract_failed", error=str(exc)[:200])
        return []
    existing: list[str] = []
    for bucket in ((context.get("tasks") or {}).values()):
        for t in bucket or []:
            if isinstance(t, dict) and t.get("title"):
                existing.append(t["title"])
    for a in plan.get("actions") or []:
        if a.get("title"):
            existing.append(a["title"])
    # These patterns recognise the command part of a message, such as "plan my day to".
    from app.agents import deterministic as det_rules

    actions: list[dict[str, Any]] = []
    for d in drafts[:6]:
        title = (d.get("title") or "").strip()
        # A bare planning command ("Plan my day", "Make me a plan") is framing, not a goal.
        # Only text left over after stripping the lead-in can become a proposed task.
        residual = det_rules._PLAN_MAKE_RE.sub("", det_rules._PLAN_LEAD_RE.sub("", (d.get("source_phrase") or "").strip()))
        if not residual.strip(" .,:;-"):
            continue
        if len(title) < 3 or d.get("parent_id") or _title_covered(title, existing):
            continue
        action: dict[str, Any] = {
            "type": "create_task",
            "title": title,
            "reason": "Mentioned in your plan request, so it becomes a tracked task.",
        }
        if d.get("due_at") is not None:
            try:
                due = pipeline._parse_iso(d["due_at"])
                if due is not None:
                    action["due_at"] = iso(due)
            except Exception:  # noqa: BLE001
                pass
        # The draft may carry the category as an object, a dict or only a slug. Keep it only if the user has it.
        cat_obj = d.get("category")
        slug = d.get("category_slug") or getattr(cat_obj, "slug", None)
        if not slug and isinstance(cat_obj, dict):
            slug = cat_obj.get("slug")
        if slug and any(getattr(c, "slug", None) == slug for c in cats):
            action["category_slug"] = slug
        if d.get("estimate_minutes"):
            action["estimate_minutes"] = d["estimate_minutes"]
        if d.get("tags"):
            action["tags"] = list(d["tags"])[:8]
        actions.append(action)
        # So a later draft in the same message cannot propose the same task again.
        existing.append(title)
    return actions


@traced("task_planning")
async def task_planning(state: AgentState, config) -> dict:
    """Create a plan proposal: AI first, fixed rules when it fails. Nothing is saved here.

    Every version goes through ``sanitize_plan``, which drops actions on tasks the user does not own.
    """
    db, user = _ctx(config)
    now = _now(state)
    tz = _tz(state, user)
    context = state.get("context") or {}
    cats = await _categories(db, user.id)
    stage: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    plan: dict | None = None
    try:
        res = await router.complete(
            db, user,
            messages=prompts.plan_messages(state["message"], context, now, tz),
            schema=PlanProposal, task_type="plan", max_tokens=1600,
        )
        proposal = res.parsed if isinstance(res.parsed, PlanProposal) else PlanProposal.model_validate(res.parsed)
        plan = await pipeline.sanitize_plan(db, user, proposal, categories=cats, now=now, link_text=_link_text(state))
        plan["generated_by"] = f"{res.provider}:{res.model}"
        stage.update(provider=res.provider, used_ai=True, model=res.model, fallback_used=res.fallback_used)
        for w in plan.get("warnings") or []:
            stage["notes"].append(w)
    except ProviderChainError as exc:
        stage["errors"] = exc.errors[-2:]
        stage["notes"].append("Plan built with the built-in rules engine (AI unavailable).")
    except Exception as exc:  # noqa: BLE001
        log.warning("plan_llm_failed", error=str(exc)[:300])
        stage["errors"].append({"provider": "plan", "kind": "error", "message": str(exc)[:200]})
    # The AI failed or gave an unusable plan.
    if plan is None:
        det = deterministic_plan(context, now, tz)
        plan = await pipeline.sanitize_plan(db, user, det, categories=cats, now=now, link_text=_link_text(state))
        plan["generated_by"] = "rules"
        stage["notes"].append("Plan built with the built-in rules engine.")
    # Goals the user explicitly names in a planning request ("…to learn LangGraph and apply to three
    # jobs") should become proposed tasks — unless an existing task already covers them. Extraction is
    # deterministic here so planning never depends on a second LLM round-trip for new-task detection.
    goal_actions = (
        # With attached tasks the plan is about those tasks only, so no new ones are proposed.
        [] if state.get("selected_task_ids")
        else await _plan_goal_actions(db, user, state.get("message", ""), context, plan, now, tz, cats)
    )
    if goal_actions:
        # These sentences come from deterministic_plan and are no longer true once new tasks are added.
        base_summary = (plan.get("summary") or "").replace(
            "No task changes are proposed — this is a read-only focus order. Nothing will be modified.", ""
        ).replace(
            "Approving this plan applies the time-slot changes listed under actions. Nothing changes unless you approve.", ""
        ).strip()
        merged_actions = [*(plan.get("actions") or []), *goal_actions]
        merged = {
            "title": plan.get("title") or "Plan",
            "summary": base_summary,
            "actions": merged_actions,
            "warnings": plan.get("warnings") or [],
        }
        generated_by = plan.get("generated_by")
        # Check the merged list again, because the new actions have not been validated yet.
        plan = await pipeline.sanitize_plan(db, user, merged, categories=cats, now=now, link_text=_link_text(state))
        plan["generated_by"] = generated_by
        goal_titles = [a["title"] for a in (plan.get("actions") or []) if a.get("type") == "create_task"]
        if plan.get("actions"):
            extra = ""
            if goal_titles:
                extra = "\n\nNew task(s) from your request:\n" + "\n".join(f"- {t}" for t in goal_titles[:8])
            plan["summary"] = (
                f"{plan.get('summary') or ''}\n\nApproving this plan applies the actions below. "
                f"Nothing changes unless you approve.{extra}"
            ).strip()
    # Readable text for each action on the approval card.
    for a in plan.get("actions") or []:
        a["label"] = pipeline.plan_action_label(a)
    meta = _with_stage(state.get("meta"), "plan", stage)
    return {"plan": plan, "meta": meta}


# ---------------------------------------------------------------------------
# Nodes: changes asked for in chat (create, edit, complete, delete)
# ---------------------------------------------------------------------------

# Limits the prompt size for users with many tasks.
MAX_LISTED_TASKS = 120
# A delete word followed within 60 characters by a word that points at tasks.
DELETE_TASKS_RE = re.compile(
    r"\b(delete|remove|trash|erase|get rid of)\b.{0,60}\b(tasks?|these|those|them|duplicates|everything|all)\b", re.I | re.S
)


async def _listed_tasks(db, user, only_ids: list[str] | None, tz: str) -> tuple[str, dict[str, str]]:
    """Open tasks as short lines, newest first. Short ids (T1, T2…) are cheaper and safer for a model than UUIDs."""
    stmt = select(Task).where(Task.user_id == user.id, Task.parent_id.is_(None), Task.status == "active")
    if only_ids:
        stmt = stmt.where(Task.id.in_([uuid.UUID(i) for i in only_ids]))
    # One extra row shows whether the list was cut off.
    rows = list((await db.execute(stmt.order_by(Task.created_at.desc()).limit(MAX_LISTED_TASKS + 1))).unique().scalars().all())
    ids: dict[str, str] = {}
    lines = [
        "The user attached exactly these tasks. 'These' or 'them' means this list; do not touch anything else." if only_ids
        else "The user's open tasks, newest first:"
    ]
    for i, t in enumerate(rows[:MAX_LISTED_TASKS], 1):
        ids[f"T{i}"] = str(t.id)
        due = _fmt_local(t.due_at, tz)
        lines.append(f"T{i} | {t.title[:110]} | P{t.priority} | added {_fmt_local(t.created_at, tz)}" + (f" | due {due}" if due else ""))
    if not rows:
        lines.append("(none)")
    elif len(rows) > MAX_LISTED_TASKS:
        lines.append(f"(only the newest {MAX_LISTED_TASKS} are listed)")
    return "\n".join(lines), ids


def _link_text(state: AgentState) -> str:
    """Everything the user wrote that a link may come from."""
    earlier = [str(t.get("content") or "") for t in state.get("history") or [] if t.get("role") == "user"]
    return "\n".join([state.get("message") or "", state.get("pasted_text") or "", *earlier])


def _changes_title(actions: list[dict]) -> str:
    """Card title such as "Create 2 tasks, delete 1 task"."""
    verbs = {"create_task": "Create", "delete_task": "Delete", "complete_task": "Complete"}
    counts: dict[str, int] = {}
    for a in actions:
        verb = verbs.get(a["type"], "Update")
        counts[verb] = counts.get(verb, 0) + 1
    return ", ".join(f"{verb} {n} task{'s' if n != 1 else ''}" for verb, n in counts.items()).capitalize()


async def _changes_without_ai(db, user, state: AgentState, cats, now: datetime, tz: str) -> tuple[str, list[PlanAction]]:
    """Rule-based version of ``propose_changes``. Returns (reply text, actions).

    With attached tasks it can delete or schedule them. Without them it can only create tasks: guessing
    which task to delete would be unsafe.
    """
    message = state.get("message", "")
    selected = state.get("selected_task_ids") or []
    context = state.get("context") or {}
    if selected:
        if DELETE_TASKS_RE.search(message):
            return "Move the attached tasks to Trash?", [PlanAction(type="delete_task", task_id=i) for i in selected]
        if SELECTION_CHANGE_RE.search(message):
            proposal = deterministic_plan(context, now, tz)
            return proposal.summary, proposal.actions
        return _chat_fallback(message, context, user), []
    if DELETE_TASKS_RE.search(message):
        return (
            "I need an AI model to work out which tasks you mean, and none is available right now. "
            "You can tick the tasks in your list and choose Delete instead."
        ), []
    # "Can you call the bank?" is a request although it ends with a question mark.
    request = re.sub(r"^\s*(can|could|will|would) you\s+", "", message, flags=re.I)
    if message.rstrip().endswith("?") and not pipeline._TASK_VERB_START_RE.match(request):
        return _chat_fallback(message, context, user), []  # a question, not something to do
    drafts, meta = await pipeline.extract_drafts(db, user, message, now=now, tz_name=tz, categories=cats, use_ai=False)
    if not drafts:
        return (meta.get("notes") or ["I couldn't find a task in that message. Tell me what needs doing."])[0], []
    await pipeline.classify_drafts(db, user, drafts, categories=cats, use_ai=False)
    # extract_drafts returns dicts for the capture flow; convert them into plan actions.
    actions = [
        PlanAction(
            type="create_task", title=d["title"], description=d.get("description"), due_at=iso(pipeline._parse_iso(d.get("due_at"))),
            estimate_minutes=d.get("estimate_minutes"), category_slug=d.get("category_slug"), tags=d.get("tags") or [],
            subtasks=[s if isinstance(s, str) else s.get("title", "") for s in d.get("subtasks") or []],
            recurrence_freq=(d.get("recurrence") or {}).get("freq"), after_action=d.get("depends_on_index"),
        )
        for d in drafts
    ]
    return "Here's what I understood from your message.", actions


@traced("propose_changes")
async def propose_changes(state: AgentState, config) -> dict:
    """Turn a chat message into proposed changes. They only run after the approval step."""
    db, user = _ctx(config)
    now = _now(state)
    tz = _tz(state, user)
    cats = await _categories(db, user.id)
    message = state.get("message", "")
    stage: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    # ids maps the short ids shown to the model (T1) back to real task ids.
    listed, ids = await _listed_tasks(db, user, state.get("selected_task_ids"), tz)
    try:
        res = await router.complete(
            db, user, messages=prompts.change_messages(message, listed, state.get("history") or [], now, tz),
            schema=ChangeRequest, task_type="chat", max_tokens=2400,
        )
        change = res.parsed if isinstance(res.parsed, ChangeRequest) else ChangeRequest.model_validate(res.parsed)
        reply = change.reply.strip()
        # Deletes come in their own list. Merge both lists without deleting a task twice.
        deletes = list(dict.fromkeys(change.delete_task_ids))
        actions = [a for a in change.actions if not (a.type == "delete_task" and a.task_id in deletes)]
        actions += [PlanAction(type="delete_task", task_id=ref) for ref in deletes]
        # An id the model made up stays as it is and is removed by sanitize_plan below.
        for a in actions:
            a.task_id = ids.get(a.task_id or "", a.task_id)
            a.depends_on_task_id = ids.get(a.depends_on_task_id or "", a.depends_on_task_id)
        stage.update(provider=res.provider, used_ai=True, model=res.model, fallback_used=res.fallback_used)
    # No provider, a timeout or bad output: the rules below still give the user an answer.
    except Exception as exc:  # noqa: BLE001
        if not isinstance(exc, ProviderChainError):
            log.warning("change_request_failed", error=str(exc)[:300])
        stage["errors"] = exc.errors[-2:] if isinstance(exc, ProviderChainError) else [{"provider": "chat", "kind": "error", "message": str(exc)[:200]}]
        stage["notes"].append("Used the built-in rules (AI unavailable).")
        reply, actions = await _changes_without_ai(db, user, state, cats, now, tz)
    plan = await pipeline.sanitize_plan(
        db, user, PlanProposal(title="Changes", summary=reply, actions=actions), categories=cats, now=now,
        link_text=_link_text(state),
    )
    created = [a for a in plan["actions"] if a["type"] == "create_task"]
    # The model may forget the link. With one new task it is clear where the link belongs.
    if len(created) == 1 and not created[0].get("link"):
        link = pick_link(state.get("pasted_text") or message)
        if link:
            created[0]["link"] = link
    if state.get("pasted_text") and not stage["used_ai"]:
        for a in created:
            a.pop("description", None)  # no model to summarise it, so the full text is used
    # Safety: with attached tasks, drop every change to another task, whatever the model proposed.
    if state.get("selected_task_ids"):
        allowed = set(state["selected_task_ids"])
        plan["actions"] = [a for a in plan["actions"] if a.get("task_id") is None or a["task_id"] in allowed]
    for a in plan["actions"]:
        a["label"] = pipeline.plan_action_label(a)
    meta = _with_stage(state.get("meta"), "changes", stage)
    # Nothing to approve: answer with text only, and the graph skips the approval step.
    if not plan["actions"]:
        return {"answer": "\n\n".join([reply or "I'm not sure what to change. Can you tell me a bit more?", *plan["warnings"]]), "meta": meta}
    plan["title"] = _changes_title(plan["actions"])
    return {"plan": plan, "meta": meta}


def route_after_planning(state: AgentState) -> str:
    """Ask for approval only when there is something to approve."""
    plan = state.get("plan") or {}
    return "human_approval" if plan.get("actions") else "respond"


@traced("human_approval")
async def human_approval(state: AgentState) -> dict:
    """Pauses the graph with interrupt(); resumes with {"approved": bool, "edits": {...}}."""
    plan = state.get("plan") or {}
    pasted_text = state.get("pasted_text")
    # LangGraph runs this node again from the top after the user answers, so nothing before interrupt()
    # may have side effects.
    actions = []
    for action in plan.get("actions") or []:
        item = {**action, "label": action.get("label") or pipeline.plan_action_label(action)}
        # Show the full pasted text on the card when there is no AI summary. It becomes the description.
        if pasted_text and action.get("type") == "create_task" and not action.get("description"):
            item["description"] = pasted_text
        actions.append(item)
    payload = {
        "type": "approval_request",
        "pasted_text": pasted_text,
        "title": plan.get("title") or "Approve plan",
        "summary": plan.get("summary") or "",
        "actions": actions,
        "warnings": plan.get("warnings") or [],
    }
    # First run: stops here and saves the state. After the user's answer: returns that answer.
    decision = interrupt(payload)
    if isinstance(decision, dict):
        out = {
            "approved": bool(decision.get("approved")),
            "edits": decision.get("edits") if isinstance(decision.get("edits"), dict) else None,
        }
    else:
        out = {"approved": bool(decision), "edits": None}
    score("human_approved", out["approved"])
    return {"approval_decision": out}


def route_after_approval(state: AgentState) -> str:
    """Only an explicit approval leads to ``execute_actions``, the node that changes tasks."""
    decision = state.get("approval_decision") or {}
    return "execute_actions" if decision.get("approved") else "respond"


@traced("execute_actions")
async def execute_actions(state: AgentState, config) -> dict:
    """Apply the approved actions to the database and list what happened.

    This is the only node that changes tasks. Each action is run separately, so one failure does not
    stop the others.
    """
    db, user = _ctx(config)
    now = _now(state)
    cats = await _categories(db, user.id)
    plan = state.get("plan") or {}
    decision = state.get("approval_decision") or {}
    edits = decision.get("edits") or {}
    actions = list(plan.get("actions") or [])
    stage: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    # The client may send its own version of the list. It is not trusted: it gets the same checks as AI output.
    if isinstance(edits.get("actions"), list) and edits.get("actions"):
        try:
            proposal = PlanProposal(
                title=plan.get("title") or "Plan", summary=plan.get("summary") or "",
                actions=[PlanAction.model_validate(a) for a in edits["actions"]], warnings=[],
            )
            cleaned = await pipeline.sanitize_plan(db, user, proposal, categories=cats, now=now, link_text=_link_text(state))
            actions = cleaned["actions"]
            stage["notes"].append("Applied your edited action list.")
        except Exception as exc:  # noqa: BLE001
            log.warning("plan_edits_invalid", error=str(exc)[:200])
            stage["notes"].append("Your edited actions could not be validated, so the original plan was used.")
    # Positions in the list that the user unticked on the approval card.
    remove = edits.get("remove") if isinstance(edits.get("remove"), list) else []
    results, errors = await pipeline.execute_plan_actions(
        db, user, actions, categories=cats, now=now, edits={"remove": remove},
        original_text=state.get("pasted_text") or state.get("message"), pasted=bool(state.get("pasted_text")),
    )
    stage["errors"] = [{"provider": "execution", "kind": "error", "message": e} for e in errors]
    done = [r for r in results if r.get("status") == "done"]
    lines: list[str] = []
    if results:
        score("actions_completed_fraction", len(done) / len(results))
    if done:
        lines.append(f"Done — **{len(done)} change{'s' if len(done) != 1 else ''} applied**:")
    else:
        lines.append("Approved, but no changes were applied:")
    for r in results:
        mark = "Done" if r.get("status") == "done" else ("Skipped" if r.get("status") == "skipped" else "Failed")
        lines.append(f"- **{mark}:** {r.get('detail') or r.get('type')}")
    for e in errors:
        lines.append(f"- ⚠️ {e}")
    return {
        "execution": results,
        "answer": "\n".join(lines),
        "answer_meta": {"answer_kind": "plan_execution", "results": results},
        "meta": _with_stage(state.get("meta"), "execute_actions", stage),
    }


# ---------------------------------------------------------------------------
# Nodes: email drafting (never sends)
# ---------------------------------------------------------------------------

EMAIL_PURPOSE_LABELS = {
    "application": "application", "follow_up": "follow-up", "thank_you": "thank-you",
    "interview_confirmation": "interview confirmation", "negotiation": "offer discussion",
}


@traced("draft_email")
async def draft_email(state: AgentState, config) -> dict:
    """Write an email draft and save it. Sending is a separate, confirmed step on the email endpoint."""
    db, user = _ctx(config)
    now = _now(state)
    draft, dmeta = await email_service.draft_for_message(db, user, state.get("message", ""), now=now)
    # Data for the draft card in the chat.
    info = {
        "id": str(draft.id),
        "to_email": draft.to_email,
        "subject": draft.subject,
        "body": draft.body,
        "purpose": draft.purpose,
        "status": draft.status,
        "job_application_id": str(draft.job_application_id) if draft.job_application_id else None,
        "needs_recipient": not bool(draft.to_email),
    }
    if draft.job_application_id:
        from app.models.job import JobApplication

        job = await db.get(JobApplication, draft.job_application_id)
        if job is not None:
            info["company"] = job.company
            info["role"] = job.role
    to_txt = f" to **{draft.to_email}**" if draft.to_email else " (no recipient yet — add one before sending)"
    answer = (
        f"I drafted a {EMAIL_PURPOSE_LABELS.get(draft.purpose or '', 'follow-up')} email{to_txt} with the subject "
        f"**“{draft.subject}”**.\n\nIt's saved as a draft and **nothing has been sent**. Review or edit it, then approve "
        "sending explicitly when you're ready."
    )
    meta = dmeta or {}
    stage = {
        "provider": meta.get("provider", "rules"), "used_ai": bool(meta.get("used_ai")), "model": meta.get("model"),
        "notes": list(meta.get("notes") or []) + (["Add a recipient before sending."] if not draft.to_email else []),
        "errors": list(meta.get("errors") or []),
    }
    return {
        "answer": answer,
        "answer_meta": {"answer_kind": "email_draft", "email_draft": info},
        "meta": _with_stage(state.get("meta"), "email_draft", stage),
    }


# ---------------------------------------------------------------------------
# Nodes: response
# ---------------------------------------------------------------------------

@traced("respond")
async def respond(state: AgentState) -> dict:
    """Last node: every path ends here. Picks the final reply text."""
    answer = state.get("answer")
    if answer:
        return {"response": answer}
    # No answer yet: the user rejected the plan, or there is a plan without actions to show.
    decision = state.get("approval_decision")
    if decision is not None and not decision.get("approved"):
        return {"response": "No changes were made. Tell me what you'd like instead."}
    plan = state.get("plan")
    if plan:
        return {"response": f"**{plan.get('title') or 'Plan'}**\n\n{plan.get('summary') or ''}".strip()}
    return {"response": "Done."}


# ---------------------------------------------------------------------------
# Graph compilation
# ---------------------------------------------------------------------------

def build_graph(checkpointer=None):
    """Connect the nodes. The checkpointer saves the state, which makes pause and resume possible."""
    builder = StateGraph(AgentState)
    builder.add_node("intent_recognition", intent_recognition)
    builder.add_node("propose_changes", propose_changes)
    builder.add_node("context_retrieval", context_retrieval)
    builder.add_node("answer_query", answer_query)
    builder.add_node("chat_respond", chat_respond)
    builder.add_node("task_planning", task_planning)
    builder.add_node("human_approval", human_approval)
    builder.add_node("execute_actions", execute_actions)
    builder.add_node("draft_email", draft_email)
    builder.add_node("respond", respond)

    builder.add_edge(START, "intent_recognition")
    # Every intent needs the context first; the intent only decides what comes after it.
    builder.add_edge("intent_recognition", "context_retrieval")

    builder.add_conditional_edges(
        "context_retrieval", route_context,
        {
            "propose_changes": "propose_changes", "answer_query": "answer_query", "task_planning": "task_planning",
            "draft_email": "draft_email", "chat_respond": "chat_respond",
        },
    )
    builder.add_edge("answer_query", "respond")
    builder.add_edge("chat_respond", "respond")
    for proposer in ("task_planning", "propose_changes"):
        builder.add_conditional_edges(
            proposer, route_after_planning, {"human_approval": "human_approval", "respond": "respond"}
        )
    builder.add_conditional_edges(
        "human_approval", route_after_approval, {"execute_actions": "execute_actions", "respond": "respond"}
    )
    builder.add_edge("execute_actions", "respond")
    builder.add_edge("draft_email", "respond")
    builder.add_edge("respond", END)
    return builder.compile(checkpointer=checkpointer)


# The compiled graph is kept for reuse, with the id of the saver it was built for.
_graph: Any = None
_graph_saver_id: int | None = None


def get_graph():
    """Return the compiled graph. It is rebuilt when the checkpointer was replaced (startup, tests)."""
    global _graph, _graph_saver_id
    saver = get_checkpointer()
    if _graph is None or _graph_saver_id != id(saver):
        _graph = build_graph(saver)
        _graph_saver_id = id(saver)
    return _graph


def reset_graph_cache() -> None:
    """Forget the compiled graph, so the next call builds a new one."""
    global _graph, _graph_saver_id
    _graph = None
    _graph_saver_id = None
