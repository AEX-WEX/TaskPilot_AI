"""TaskPilot's LangGraph workflow.

Stateful graph with checkpoints, bounded loops (single pass, recursion limit enforced) and a
human-approval gate implemented with ``interrupt()``:

    intent_recognition
      ├─ ingest → extract_tasks → classify_tasks → evaluate_priorities → deadline_dependency
      │            → execute_create_tasks → respond
      ├─ query  → context_retrieval → answer_query → respond
      ├─ plan   → context_retrieval → task_planning → [human_approval] → execute_actions → respond
      ├─ email  → context_retrieval → draft_email → respond
      └─ chat   → context_retrieval → chat_respond → respond

CRUD never goes through the LLM: the REST endpoints call the task service directly.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select

from app.agents import answers, pipeline, prompts
from app.agents.schemas import PlanAction, PlanProposal
from app.core.logging import get_logger
from app.core.timeutil import ensure_utc, get_zone, iso
from app.graphs.checkpointer import get_checkpointer
from app.llm_providers.base import ProviderChainError
from app.llm_providers.router import router
from app.models.task import Category
from app.services import email as email_service
from app.services import tasks as task_service
from app.services.context import build_context

log = get_logger("graphs.task")


class AgentState(TypedDict, total=False):
    message: str
    timezone: str
    now: str
    intent: str
    intent_confidence: float
    drafts: list[dict[str, Any]]
    dependency_analysis: dict[str, Any]
    created: list[dict[str, Any]]
    context: dict[str, Any]
    answer: str
    answer_meta: dict[str, Any]
    plan: dict[str, Any] | None
    approval_decision: dict[str, Any] | None
    execution: list[dict[str, Any]]
    response: str
    meta: dict[str, Any]
    history: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Node helpers
# ---------------------------------------------------------------------------

def _ctx(config) -> tuple[Any, Any]:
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
    return state.get("timezone") or getattr(user, "timezone", None) or "UTC"


async def _categories(db, user_id) -> list[Category]:
    return list(
        (await db.execute(select(Category).where(Category.user_id == user_id).order_by(Category.sort_order.asc()))).scalars().all()
    )


def _with_stage(meta: dict | None, stage: str, stage_meta: dict) -> dict:
    meta = dict(meta or {})
    meta["stages"] = {**(meta.get("stages") or {}), stage: stage_meta}
    meta["notes"] = list(dict.fromkeys([*(meta.get("notes") or []), *(stage_meta.get("notes") or [])]))
    meta["errors"] = [*(meta.get("errors") or []), *(stage_meta.get("errors") or [])]
    if stage_meta.get("used_ai"):
        meta["used_ai"] = True
    if stage == "extract" and stage_meta.get("provider"):
        meta["provider"] = stage_meta["provider"]
    if stage_meta.get("model"):
        meta["model"] = stage_meta["model"]
    return meta


def _fmt_local(value: str | datetime | None, tz_name: str) -> str | None:
    dt = pipeline._parse_iso(value)
    if dt is None:
        return None
    return dt.astimezone(get_zone(tz_name)).strftime("%a %d %b, %H:%M")


# ---------------------------------------------------------------------------
# Nodes: routing
# ---------------------------------------------------------------------------

async def intent_recognition(state: AgentState) -> dict:
    intent, confidence = pipeline.detect_intent(state.get("message", ""))
    return {"intent": intent, "intent_confidence": confidence}


def route_intent(state: AgentState) -> str:
    intent = state.get("intent") or "ingest"
    return intent if intent in {"ingest", "query", "plan", "email", "chat"} else "ingest"


# ---------------------------------------------------------------------------
# Nodes: ingest branch
# ---------------------------------------------------------------------------

async def extract_tasks(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    now = _now(state)
    tz = _tz(state, user)
    cats = await _categories(db, user.id)
    drafts, stage_meta = await pipeline.extract_drafts(
        db, user, state["message"], now=now, tz_name=tz, categories=cats,
    )
    meta = _with_stage(state.get("meta"), "extract", stage_meta)
    return {"drafts": drafts, "meta": meta}


def route_after_extract(state: AgentState) -> str:
    return "continue" if state.get("drafts") else "respond"


async def classify_tasks(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    cats = await _categories(db, user.id)
    drafts = [dict(d) for d in (state.get("drafts") or [])]
    stage_meta = await pipeline.classify_drafts(db, user, drafts, categories=cats)
    meta = _with_stage(state.get("meta"), "classify", stage_meta)
    return {"drafts": drafts, "meta": meta}


async def evaluate_priorities(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    cats = await _categories(db, user.id)
    drafts = [dict(d) for d in (state.get("drafts") or [])]
    stage_meta = await pipeline.assess_priorities(
        db, user, drafts, categories=cats, now=_now(state), tz_name=_tz(state, user),
    )
    meta = _with_stage(state.get("meta"), "priority", stage_meta)
    return {"drafts": drafts, "meta": meta}


async def deadline_dependency(state: AgentState, config) -> dict:
    drafts = [dict(d) for d in (state.get("drafts") or [])]
    deps: list[dict] = []
    warnings: list[str] = []
    for i, d in enumerate(drafts):
        dep = d.get("depends_on_index")
        if dep is None or not isinstance(dep, int) or not (0 <= dep < len(drafts)):
            continue
        deps.append({
            "task_index": i, "depends_on_index": dep,
            "title": d["title"], "depends_on_title": drafts[dep]["title"],
        })
        due = pipeline._parse_iso(d.get("due_at"))
        dep_due = pipeline._parse_iso(drafts[dep].get("due_at"))
        if due is not None and dep_due is not None and due <= dep_due:
            warnings.append(
                f"“{d['title']}” is due before “{drafts[dep]['title']}”, which it depends on. "
                "You may want to move it to after the prerequisite is done."
            )
    seen: dict[str, int] = {}
    for i, d in enumerate(drafts):
        key = re.sub(r"[^a-z0-9 ]", "", d["title"].lower()).strip()
        if key and key in seen:
            warnings.append(f"Task {i + 1} looks similar to task {seen[key] + 1}. Check whether they are duplicates.")
        else:
            seen[key] = i
    analysis = {"dependencies": deps, "warnings": warnings}
    stage_meta = {
        "provider": "rules", "used_ai": False, "notes": warnings[:3], "errors": [],
        "dependency_analysis": analysis,
    }
    return {"dependency_analysis": analysis, "meta": _with_stage(state.get("meta"), "deadline_dependency", stage_meta)}


async def execute_create_tasks(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    now = _now(state)
    cats = await _categories(db, user.id)
    drafts = state.get("drafts") or []
    meta = dict(state.get("meta") or {})
    ai_used = bool(meta.get("used_ai")) or any(
        d.get("category_source") == "ai" or d.get("ai_suggested_priority") is not None for d in drafts
    )
    source = "ai" if ai_used else "nl"
    created_tasks = await pipeline.persist_drafts(
        db, user, drafts, categories=cats, now=now, source=source, meta=meta,
    )
    serialized = await task_service.serialize_tasks(db, user.id, created_tasks, now=now)
    meta["source"] = source
    return {"created": [s.model_dump(mode="json") for s in serialized], "meta": meta}


# ---------------------------------------------------------------------------
# Nodes: context retrieval + query / chat
# ---------------------------------------------------------------------------

async def context_retrieval(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    context = await build_context(
        db, user, now=_now(state), query=state.get("message"), include_apps=True,
    )
    return {"context": context}


def route_context(state: AgentState) -> str:
    intent = state.get("intent") or "chat"
    return {
        "query": "answer_query", "plan": "task_planning", "email": "draft_email", "chat": "chat_respond",
    }.get(intent, "chat_respond")


async def answer_query(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    context = state.get("context") or {}
    message = state.get("message", "")
    structured = answers.answer_structured_query(message, context)
    stage: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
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


async def chat_respond(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    message = state.get("message", "")
    context = state.get("context") or {}
    stage: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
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
    counts = context.get("counts") or {}
    tasks = context.get("tasks") or {}
    actions: list[PlanAction] = []
    planned_ids: set[str] = set()
    for t in (tasks.get("with_suggested_due") or [])[:5]:
        if t.get("suggested_due_at") and not t.get("due_at"):
            actions.append(
                PlanAction(
                    type="update_task", task_id=t["id"], due_at=t["suggested_due_at"],
                    reason="Accept the suggested deadline so this high-priority task gets a concrete slot.",
                )
            )
            planned_ids.add(t["id"])

    top = tasks.get("top_ranked") or []
    # Give the most important undated tasks a concrete time slot today so the plan is actionable.
    undated = [
        t for t in top
        if not t.get("due_at") and not t.get("suggested_due_at") and t["id"] not in planned_ids
        and int(t.get("priority", 2)) <= 2
    ][:3]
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
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return {w for w in words if len(w) > 1 and w not in _TITLE_STOPWORDS}


def _title_covered(candidate: str, existing: list[str]) -> bool:
    """True when an existing (or already-proposed) task already covers this goal."""
    cand = _title_tokens(candidate)
    if not cand:
        return True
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
        existing.append(title)
    return actions


async def task_planning(state: AgentState, config) -> dict:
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
        plan = await pipeline.sanitize_plan(db, user, proposal, categories=cats, now=now)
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
    if plan is None:
        det = deterministic_plan(context, now, tz)
        plan = await pipeline.sanitize_plan(db, user, det, categories=cats, now=now)
        plan["generated_by"] = "rules"
        stage["notes"].append("Plan built with the built-in rules engine.")
    # Goals the user explicitly names in a planning request ("…to learn LangGraph and apply to three
    # jobs") should become proposed tasks — unless an existing task already covers them. Extraction is
    # deterministic here so planning never depends on a second LLM round-trip for new-task detection.
    goal_actions = await _plan_goal_actions(db, user, state.get("message", ""), context, plan, now, tz, cats)
    if goal_actions:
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
        plan = await pipeline.sanitize_plan(db, user, merged, categories=cats, now=now)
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
    for a in plan.get("actions") or []:
        a["label"] = pipeline.plan_action_label(a)
    meta = _with_stage(state.get("meta"), "plan", stage)
    return {"plan": plan, "meta": meta}


def route_after_planning(state: AgentState) -> str:
    plan = state.get("plan") or {}
    return "human_approval" if plan.get("actions") else "respond"


async def human_approval(state: AgentState) -> dict:
    """Pauses the graph with interrupt(); resumes with {"approved": bool, "edits": {...}}."""
    plan = state.get("plan") or {}
    payload = {
        "type": "approval_request",
        "title": plan.get("title") or "Approve plan",
        "summary": plan.get("summary") or "",
        "actions": [
            {**a, "label": a.get("label") or pipeline.plan_action_label(a)} for a in (plan.get("actions") or [])
        ],
        "warnings": plan.get("warnings") or [],
    }
    decision = interrupt(payload)
    if isinstance(decision, dict):
        out = {
            "approved": bool(decision.get("approved")),
            "edits": decision.get("edits") if isinstance(decision.get("edits"), dict) else None,
        }
    else:
        out = {"approved": bool(decision), "edits": None}
    return {"approval_decision": out}


def route_after_approval(state: AgentState) -> str:
    decision = state.get("approval_decision") or {}
    return "execute_actions" if decision.get("approved") else "respond"


async def execute_actions(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    now = _now(state)
    cats = await _categories(db, user.id)
    plan = state.get("plan") or {}
    decision = state.get("approval_decision") or {}
    edits = decision.get("edits") or {}
    actions = list(plan.get("actions") or [])
    stage: dict[str, Any] = {"provider": "rules", "used_ai": False, "notes": [], "errors": []}
    if isinstance(edits.get("actions"), list) and edits.get("actions"):
        try:
            proposal = PlanProposal(
                title=plan.get("title") or "Plan", summary=plan.get("summary") or "",
                actions=[PlanAction.model_validate(a) for a in edits["actions"]], warnings=[],
            )
            cleaned = await pipeline.sanitize_plan(db, user, proposal, categories=cats, now=now)
            actions = cleaned["actions"]
            stage["notes"].append("Applied your edited action list.")
        except Exception as exc:  # noqa: BLE001
            log.warning("plan_edits_invalid", error=str(exc)[:200])
            stage["notes"].append("Your edited actions could not be validated, so the original plan was used.")
    remove = edits.get("remove") if isinstance(edits.get("remove"), list) else []
    results, errors = await pipeline.execute_plan_actions(
        db, user, actions, categories=cats, now=now, edits={"remove": remove},
    )
    stage["errors"] = [{"provider": "execution", "kind": "error", "message": e} for e in errors]
    done = [r for r in results if r.get("status") == "done"]
    lines: list[str] = []
    if done:
        lines.append(f"Plan approved — **{len(done)} change{'s' if len(done) != 1 else ''} applied**:")
    else:
        lines.append("Plan approved, but no changes were applied:")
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


async def draft_email(state: AgentState, config) -> dict:
    db, user = _ctx(config)
    now = _now(state)
    draft, dmeta = await email_service.draft_for_message(db, user, state.get("message", ""), now=now)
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

def _format_created(created: list[dict], tz_name: str, meta: dict) -> str:
    lines = [
        f"Captured **{len(created)} task{'s' if len(created) != 1 else ''}** from your message. "
        "Everything is editable — AI suggestions stay labelled until you confirm them.",
        "",
    ]
    for i, t in enumerate(created, 1):
        cat = (t.get("category") or {}).get("name") or "Uncategorised"
        lines.append(f"{i}. **{t['title']}** — {cat} · {t['priority_code']} {t['priority_label']}")
        details: list[str] = []
        cap = ((t.get("ai_meta") or {}).get("capture") or {})
        due_local = _fmt_local(t.get("due_at"), tz_name)
        if due_local:
            hint = f" (“{cap.get('due_phrase')}”)" if cap.get("due_phrase") else ""
            details.append(f"Due {due_local}{hint}")
        if t.get("suggested_due_at") and not t.get("due_at"):
            details.append(
                f"Suggested deadline {_fmt_local(t['suggested_due_at'], tz_name)} — not applied, confirm it in the task"
            )
        if t.get("priority_source") == "ai" and t.get("ai_priority_reason"):
            details.append(f"AI suggested {t['priority_code']}: {t['ai_priority_reason']}")
        elif t.get("priority_source") == "user":
            details.append("Priority set manually")
        for d in t.get("depends_on") or []:
            details.append(f"Waits for “{d['title']}”")
        if t.get("tags"):
            details.append("Tags: " + ", ".join(x["name"] for x in t["tags"]))
        if t.get("recurrence"):
            details.append(f"Repeats: {t['recurrence'].get('freq')}")
        if details:
            lines.append("    · " + " · ".join(details))
    notes = [n for n in (meta.get("notes") or []) if n]
    if notes:
        lines.append("")
        for n in notes[:4]:
            lines.append(f"Note: {n}")
    if meta.get("used_ai"):
        model = meta.get("model") or ""
        lines.append("")
        lines.append(f"_Parsed with {meta.get('provider', 'AI')}{' · ' + model if model else ''}. Manual overrides always win._")
    elif meta.get("source") in ("nl", "ai"):
        lines.append("")
        lines.append("_Parsed with the built-in rules engine — no AI provider was needed._")
    return "\n".join(lines).strip()


async def respond(state: AgentState) -> dict:
    intent = state.get("intent") or "ingest"
    answer = state.get("answer")
    if intent == "ingest":
        created = state.get("created") or []
        if created:
            text = _format_created(created, state.get("timezone") or "UTC", state.get("meta") or {})
        else:
            text = answer or (
                "I couldn't find an actionable task in that message. Try something like "
                "“Send my resume to the recruiter tomorrow at 5pm, follow up with HR after three days.”"
            )
        return {"response": text}
    if intent == "plan" and not answer:
        plan = state.get("plan") or {}
        decision = state.get("approval_decision") or {}
        parts = [f"**{plan.get('title') or 'Plan'}**", "", plan.get("summary") or ""]
        if state.get("approval_decision") is not None and not decision.get("approved"):
            parts += ["", "No changes were made — you rejected this plan. Ask me to revise it anytime."]
        return {"response": "\n".join(parts).strip()}
    return {"response": answer or "Done."}


# ---------------------------------------------------------------------------
# Graph compilation
# ---------------------------------------------------------------------------

def build_graph(checkpointer=None):
    builder = StateGraph(AgentState)
    builder.add_node("intent_recognition", intent_recognition)
    builder.add_node("extract_tasks", extract_tasks)
    builder.add_node("classify_tasks", classify_tasks)
    builder.add_node("evaluate_priorities", evaluate_priorities)
    builder.add_node("deadline_dependency", deadline_dependency)
    builder.add_node("execute_create_tasks", execute_create_tasks)
    builder.add_node("context_retrieval", context_retrieval)
    builder.add_node("answer_query", answer_query)
    builder.add_node("chat_respond", chat_respond)
    builder.add_node("task_planning", task_planning)
    builder.add_node("human_approval", human_approval)
    builder.add_node("execute_actions", execute_actions)
    builder.add_node("draft_email", draft_email)
    builder.add_node("respond", respond)

    builder.add_edge(START, "intent_recognition")
    builder.add_conditional_edges(
        "intent_recognition", route_intent,
        {
            "ingest": "extract_tasks", "query": "context_retrieval", "plan": "context_retrieval",
            "email": "context_retrieval", "chat": "context_retrieval",
        },
    )
    builder.add_conditional_edges(
        "extract_tasks", route_after_extract, {"continue": "classify_tasks", "respond": "respond"}
    )
    builder.add_edge("classify_tasks", "evaluate_priorities")
    builder.add_edge("evaluate_priorities", "deadline_dependency")
    builder.add_edge("deadline_dependency", "execute_create_tasks")
    builder.add_edge("execute_create_tasks", "respond")

    builder.add_conditional_edges(
        "context_retrieval", route_context,
        {
            "answer_query": "answer_query", "task_planning": "task_planning",
            "draft_email": "draft_email", "chat_respond": "chat_respond",
        },
    )
    builder.add_edge("answer_query", "respond")
    builder.add_edge("chat_respond", "respond")
    builder.add_conditional_edges(
        "task_planning", route_after_planning, {"human_approval": "human_approval", "respond": "respond"}
    )
    builder.add_conditional_edges(
        "human_approval", route_after_approval, {"execute_actions": "execute_actions", "respond": "respond"}
    )
    builder.add_edge("execute_actions", "respond")
    builder.add_edge("draft_email", "respond")
    builder.add_edge("respond", END)
    return builder.compile(checkpointer=checkpointer)


_graph: Any = None
_graph_saver_id: int | None = None


def get_graph():
    global _graph, _graph_saver_id
    saver = get_checkpointer()
    if _graph is None or _graph_saver_id != id(saver):
        _graph = build_graph(saver)
        _graph_saver_id = id(saver)
    return _graph


def reset_graph_cache() -> None:
    global _graph, _graph_saver_id
    _graph = None
    _graph_saver_id = None
