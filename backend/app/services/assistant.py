"""Assistant conversations backed by the LangGraph task graph and its checkpointer.

Used by the /assistant routes. Each user message runs the graph in app/graphs/task_graph.py once and saves
the reply as a message. When the graph wants to change tasks it pauses with a proposal. The paused state
lives in the graph checkpoint until the user approves or rejects it (resume_conversation), or sends a new
message, which drops the proposal.
"""
from __future__ import annotations

from app.core.tracing import traced

import asyncio
import uuid
from dataclasses import dataclass
from datetime import timezone
from typing import Any

from langgraph.types import Command
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.pipeline import looks_like_pasted_post
from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.timeutil import ensure_utc, utcnow
from app.graphs.task_graph import get_graph
from app.models.ai import AssistantConversation, AssistantMessage
from app.models.task import Task
from app.models.user import User
from app.schemas.assistant import ConversationOut, MessageOut

log = get_logger("services.assistant")

# Counts single messages, not question/answer pairs.
MAX_HISTORY_TURNS = 8

# Results of one turn. The graph state is checkpointed per conversation, so these are reset on every
# message; otherwise an old plan, note or provider would show up on later replies.
_FRESH_TURN: dict[str, Any] = {
    "context": {}, "answer": "", "answer_meta": {},
    "plan": None, "approval_decision": None, "execution": [], "response": "", "meta": {},
}


class ReplyStopped(Exception):
    """The user pressed Stop while the assistant was working."""


# One reply in progress. `stopped` tells a Stop by the user apart from any other cancellation. `task` is empty
# until the graph starts.
@dataclass
class _Run:
    stopped: bool = False
    task: asyncio.Task | None = None


# Replies in progress, by conversation. In-process: the API runs as a single worker.
_runs: dict[uuid.UUID, _Run] = {}


def stop_reply(conversation_id: uuid.UUID) -> bool:
    """Stop the reply in progress.

    Returns False if there is none. Does not check the owner: the route does that first.
    """
    run = _runs.get(conversation_id)
    if run is None:
        return False
    # Set the flag before cancelling. If the graph has not started yet, _run_graph sees the
    # flag and never starts.
    run.stopped = True
    if run.task is not None:
        run.task.cancel()
    return True


def _thread_config(conversation_id: uuid.UUID, db: AsyncSession | None = None, user: User | None = None) -> dict:
    """Graph config for one conversation.

    `thread_id` selects its checkpoint. The db session and user are passed here, not in the state, because the
    state is saved to the checkpoint. The recursion limit stops endless loops.
    """
    conf: dict[str, Any] = {"thread_id": f"conv:{conversation_id}"}
    if db is not None:
        conf["db"] = db
    if user is not None:
        conf["user"] = user
    return {"configurable": conf, "recursion_limit": int(settings.max_graph_iterations)}


def _message_out(msg: AssistantMessage) -> MessageOut:
    return MessageOut(
        id=msg.id, conversation_id=msg.conversation_id, role=msg.role, content=msg.content,
        meta=msg.meta, created_at=ensure_utc(msg.created_at),
    )


def _clean_meta(meta: dict | None) -> dict | None:
    """Keep message meta compact and JSON-safe."""
    if not meta:
        return None
    out: dict[str, Any] = {}
    for key in ("intent", "provider", "model", "used_ai", "fallback", "notes", "source"):
        if meta.get(key) is not None:
            out[key] = meta[key]
    am = meta.get("answer_meta")
    if isinstance(am, dict):
        out["answer_meta"] = am
    created = meta.get("created_task_ids")
    if created:
        out["created_task_ids"] = list(created)
    plan = meta.get("plan")
    if isinstance(plan, dict):
        out["plan"] = plan
    if meta.get("approval_decision") is not None:
        out["approval_decision"] = meta["approval_decision"]
    if meta.get("execution"):
        out["execution"] = meta["execution"]
    return out or None


async def list_conversations(db: AsyncSession, user: User, *, limit: int = 60) -> list[ConversationOut]:
    """Conversations for the sidebar, newest first, each with a short preview of the last assistant reply."""
    rows = list(
        (
            await db.execute(
                select(AssistantConversation)
                .where(AssistantConversation.user_id == user.id)
                .order_by(AssistantConversation.last_message_at.desc().nulls_last(), AssistantConversation.created_at.desc())
                .limit(limit)
            )
        ).unique().scalars().all()
    )
    out: list[ConversationOut] = []
    for conv in rows:
        msgs = sorted(conv.messages or [], key=lambda m: (ensure_utc(m.created_at), str(m.id)))
        preview = None
        for m in reversed(msgs):
            if m.role == "assistant" and (m.content or "").strip():
                preview = " ".join(m.content.split())[:140]
                break
        out.append(
            ConversationOut(
                id=conv.id, title=conv.title, last_message_at=ensure_utc(conv.last_message_at),
                created_at=ensure_utc(conv.created_at), updated_at=ensure_utc(conv.updated_at),
                preview=preview, message_count=len(msgs),
            )
        )
    return out


async def get_conversation_or_404(db: AsyncSession, user: User, conversation_id: uuid.UUID) -> AssistantConversation:
    """Load a conversation only if it belongs to the user. Someone else's id gives the same 404."""
    conv = (
        await db.execute(
            select(AssistantConversation).where(
                AssistantConversation.id == conversation_id, AssistantConversation.user_id == user.id
            )
        )
    ).unique().scalar_one_or_none()
    if conv is None:
        raise NotFoundError("Conversation not found.")
    return conv


async def create_conversation(db: AsyncSession, user: User, title: str | None = None) -> AssistantConversation:
    conv = AssistantConversation(user_id=user.id, title=(title or "New conversation").strip()[:200] or "New conversation")
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv


async def rename_conversation(db: AsyncSession, user: User, conv: AssistantConversation, title: str) -> AssistantConversation:
    clean = " ".join(title.split())[:200]
    if not clean:
        raise BadRequestError("Title cannot be empty.")
    conv.title = clean
    await db.commit()
    await db.refresh(conv)
    return conv


async def delete_conversation(db: AsyncSession, user: User, conv: AssistantConversation) -> None:
    """Delete the conversation with its messages, then its saved graph state. Commits."""
    await db.delete(conv)
    await db.commit()
    # Best-effort cleanup of checkpointed state so a stale thread cannot be resumed.
    try:
        graph = get_graph()
        saver = graph.checkpointer
        if saver is not None and hasattr(saver, "adelete_thread"):
            await saver.adelete_thread(f"conv:{conv.id}")
    except Exception as exc:  # noqa: BLE001
        log.warning("conversation_checkpoint_delete_failed", error=str(exc)[:200])


async def pending_approval_for(conversation_id: uuid.UUID) -> dict | None:
    """Read pending interrupt payload from the graph checkpoint, if any."""
    try:
        graph = get_graph()
        cfg = _thread_config(conversation_id)
        snapshot = await graph.aget_state(cfg)
        interrupts = list(getattr(snapshot, "interrupts", ()) or ())
        if not interrupts:
            return None
        value = interrupts[0].value
        return value if isinstance(value, dict) else {"type": "approval_request", "title": "Approve", "summary": str(value)}
    except Exception as exc:  # noqa: BLE001
        log.warning("pending_approval_read_failed", error=str(exc)[:200])
        return None


async def conversation_detail(db: AsyncSession, user: User, conv: AssistantConversation) -> dict:
    """Full conversation for the chat panel, including a proposal still waiting for approval, so it shows again
    after a page reload.
    """
    # On equal timestamps the user message goes before the reply.
    msgs = sorted(list(conv.messages or []), key=lambda m: (ensure_utc(m.created_at), m.role != "user"))
    pending = await pending_approval_for(conv.id)
    return {
        "id": conv.id,
        "title": conv.title,
        "messages": [_message_out(m) for m in msgs],
        "pending_approval": pending,
        "created_at": ensure_utc(conv.created_at),
        "last_message_at": ensure_utc(conv.last_message_at),
    }


def _extract_intr(result: dict) -> dict | None:
    """The approval request if this run paused for the user, else None."""
    raw = result.get("__interrupt__")
    if not raw:
        return None
    try:
        first = raw[0] if isinstance(raw, (list, tuple)) else raw
        value = getattr(first, "value", first)
        return value if isinstance(value, dict) else {"type": "approval_request", "title": "Approve", "summary": str(value)}
    except Exception:  # noqa: BLE001
        return {"type": "approval_request", "title": "Approve", "summary": "Approval required."}


def _state_meta(result: dict, extra: dict | None = None) -> dict:
    """Pick the parts of the final graph state that are saved with the assistant message."""
    meta = dict(result.get("meta") or {})
    out = {
        "intent": result.get("intent"),
        "provider": meta.get("provider", "rules"),
        "model": meta.get("model"),
        "used_ai": bool(meta.get("used_ai")),
        "fallback": bool(meta.get("fallback")),
        "notes": meta.get("notes") or [],
        "source": meta.get("source"),
        "answer_meta": result.get("answer_meta"),
    }
    if result.get("plan"):
        out["plan"] = result["plan"]
    if result.get("approval_decision") is not None:
        out["approval_decision"] = result["approval_decision"]
    if result.get("execution"):
        out["execution"] = result["execution"]
    if extra:
        out.update(extra)
    return out


@traced("run_graph")
async def _run_graph(db: AsyncSession, user: User, conversation: AssistantConversation, payload: dict) -> dict:
    """Run the graph as its own task, so stop_reply can cancel it, and with a time limit.

    Raises ReplyStopped or TimeoutError.
    """
    graph = get_graph()
    cfg = _thread_config(conversation.id, db, user)
    run = _runs[conversation.id]
    if run.stopped:
        raise ReplyStopped
    run.task = asyncio.ensure_future(graph.ainvoke(payload, cfg))
    try:
        return await asyncio.wait_for(run.task, timeout=float(settings.graph_timeout_seconds))
    except asyncio.CancelledError:
        if run.stopped:
            # A cancellation caused by Stop. Any other one is passed on unchanged below.
            raise ReplyStopped from None
        raise


async def send_message(
    db: AsyncSession, user: User, conv: AssistantConversation, content: str, timezone: str | None = None,
    task_ids: list[uuid.UUID] | None = None, pasted: bool = False,
) -> dict:
    """Answer one user message.

    Only one reply per conversation may run at a time, because two runs would write to the same checkpoint. A
    second message gets a 409 error.
    """
    conv_id = conv.id
    if conv_id in _runs:
        raise ConflictError("I'm still working on your last message. Wait for it or press Stop.", code="reply_in_progress")
    _runs[conv_id] = _Run()
    try:
        return await _send_message(db, user, conv, content, timezone, task_ids or [], pasted)
    finally:
        _runs.pop(conv_id, None)


def _history_text(message: AssistantMessage) -> str:
    """What the model sees of an earlier message, including the changes it proposed."""
    proposal = (message.meta or {}).get("pending_approval") or {}
    labels = [str(a.get("label")) for a in proposal.get("actions") or []]
    return f"{message.content}\n\nProposed changes:\n- " + "\n- ".join(labels) if labels else message.content


async def _send_message(
    db: AsyncSession, user: User, conv: AssistantConversation, content: str, timezone: str | None, task_ids: list[uuid.UUID], pasted: bool = False,
) -> dict:
    """Save the user message, run the graph, save the reply.

    The user message is committed first, so it is kept even if the run fails. Failures become a normal assistant
    message instead of an HTTP error.
    """
    text = " ".join((content or "").split()) if len(content or "") < 200 else (content or "").strip()
    if not text:
        raise BadRequestError("Message cannot be empty.")
    # Read this before the run, because the run overwrites the waiting proposal.
    pending = await pending_approval_for(conv.id)

    attached = []
    if task_ids:
        # Tasks the user attached to the message. The query keeps only the user's own top-level tasks.
        stmt = select(Task.id, Task.title).where(Task.user_id == user.id, Task.parent_id.is_(None), Task.id.in_(task_ids))
        attached = [{"id": str(i), "title": title} for i, title in (await db.execute(stmt)).all()]
        if not attached:
            raise BadRequestError("The attached tasks no longer exist.", code="tasks_missing")

    history_rows = sorted(list(conv.messages or []), key=lambda m: ensure_utc(m.created_at))
    history = [{"role": m.role, "content": _history_text(m)} for m in history_rows if m.role in ("user", "assistant")][-MAX_HISTORY_TURNS:]
    first_user_message = not any(m.role == "user" for m in history_rows)

    user_msg = AssistantMessage(
        conversation_id=conv.id, user_id=user.id, role="user", content=content[:6000],
        meta={"attached_tasks": attached} if attached else None,
    )
    db.add(user_msg)
    # Name a new conversation after its first message.
    if first_user_message and conv.title in ("New conversation", "", None):
        conv.title = (" ".join(content.split())[:70] + ("…" if len(content) > 70 else ""))[:200]
    now = utcnow()
    conv.last_message_at = now
    await db.commit()
    await db.refresh(user_msg)
    # Keep plain ids: a rollback below expires the loaded objects, and reading them would then fail.
    conv_id, user_id_saved, user_msg_id = conv.id, user.id, user_msg.id

    tz = timezone or user.timezone or "UTC"
    # The original pasted text (a job ad, for example) is kept with the tasks made from it. When the user is
    # correcting a proposal, reuse the text that the proposal came from.
    pasted_text = content if pasted or looks_like_pasted_post(content) else (pending or {}).get("pasted_text")
    state_in = {
        **_FRESH_TURN, "selected_task_ids": [t["id"] for t in attached],
        "message": content, "pasted_text": pasted_text, "timezone": tz, "now": now.isoformat(), "history": history[-6:],
    }
    try:
        result = await _run_graph(db, user, conv, state_in)
    except ReplyStopped:
        await _safe_rollback(db)
        conv = await db.get(AssistantConversation, conv_id) or conv
        result = {"response": "Stopped before I finished.", "meta": {"provider": "rules"}, "intent": "chat"}
    except asyncio.TimeoutError:
        log.warning("assistant_graph_timeout", conversation_id=str(conv_id))
        await _safe_rollback(db)
        conv = await db.get(AssistantConversation, conv_id) or conv
        result = {
            "response": "That took longer than expected, so I stopped. Nothing was changed. Please try again — or try a simpler request.",
            "meta": {"provider": "rules", "notes": ["The assistant timed out."]},
            "intent": "chat",
        }
    except Exception as exc:  # noqa: BLE001
        log.warning("assistant_graph_failed", conversation_id=str(conv_id), error=str(exc)[:400])
        await _safe_rollback(db)
        conv = await db.get(AssistantConversation, conv_id) or conv
        result = {
            "response": "Something went wrong while I was working on that, and no changes were saved. Please try again.",
            "meta": {"provider": "rules", "notes": ["Unexpected assistant error."]},
            "intent": "chat",
        }
    user = await db.get(User, user_id_saved) or user
    user_msg_id = user_msg_id

    # Either the graph paused with a proposal, or it finished with a normal answer.
    interrupt_payload = _extract_intr(result)
    if interrupt_payload is not None:
        assistant_text = f"{interrupt_payload.get('summary') or ''}\n\nNothing changes until you approve.".strip()
    else:
        assistant_text = (result.get("response") or result.get("answer") or "Done.").strip()
    meta = _state_meta(result)
    if interrupt_payload is not None:
        meta["pending_approval"] = interrupt_payload
    if pending is not None:
        # A new message replaces the proposal that was waiting, which is how the user corrects it.
        meta["notes"] = ["The earlier proposal was dropped.", *meta["notes"]]

    assistant_msg = AssistantMessage(
        conversation_id=conv.id, user_id=user.id, role="assistant", content=assistant_text, meta=meta,
    )
    db.add(assistant_msg)
    conv.last_message_at = utcnow()
    await db.commit()
    await db.refresh(user_msg)
    await db.refresh(assistant_msg)
    return {
        "conversation_id": conv.id,
        "messages": [_message_out(user_msg), _message_out(assistant_msg)],
        "pending_approval": interrupt_payload,
        "meta": meta,
    }


@traced("resume_conversation")
async def resume_conversation(db: AsyncSession, user: User, conv: AssistantConversation, approved: bool, edits: dict | None = None) -> dict:
    """Continue a paused graph with the user's decision and save the result as a message.

    On approval the graph changes the tasks. `edits` holds the user's changes to the proposal. Raises 400 if
    nothing is waiting.
    """
    pending = await pending_approval_for(conv.id)
    if pending is None:
        raise BadRequestError("There is no pending approval for this conversation.", code="no_pending_approval")
    cfg = _thread_config(conv.id, db, user)
    try:
        result = await asyncio.wait_for(
            get_graph().ainvoke(Command(resume={"approved": bool(approved), "edits": edits or {}}), cfg),
            timeout=float(settings.graph_timeout_seconds),
        )
    except asyncio.TimeoutError:
        await _safe_rollback(db)
        # Unlike a timeout in _send_message, some approved changes may already be saved, so tell the user.
        result = {"response": "That took longer than expected, so I stopped. Some changes may not have been applied — check your task list.", "meta": {"provider": "rules"}, "intent": "plan", "approval_decision": {"approved": bool(approved)}}
    except Exception as exc:  # noqa: BLE001
        log.warning("assistant_resume_failed", conversation_id=str(conv.id), error=str(exc)[:400])
        await _safe_rollback(db)
        raise BadRequestError("The plan could not be resumed. Please check your task list and try again.", code="resume_failed") from exc

    interrupt_payload = _extract_intr(result)
    if interrupt_payload is not None:
        assistant_text = "I still need your approval to continue. Please review the updated plan."
    elif result.get("response"):
        assistant_text = str(result["response"]).strip()
    elif result.get("answer"):
        assistant_text = str(result["answer"]).strip()
    else:
        assistant_text = "No changes were made." if not approved else "Plan applied."
    meta = _state_meta(result)
    if interrupt_payload is not None:
        meta["pending_approval"] = interrupt_payload
    msg = AssistantMessage(
        conversation_id=conv.id, user_id=user.id, role="assistant", content=assistant_text, meta=meta,
    )
    db.add(msg)
    conv.last_message_at = utcnow()
    await db.commit()
    await db.refresh(msg)
    return {
        "conversation_id": conv.id,
        "messages": [_message_out(msg)],
        "pending_approval": interrupt_payload,
        "meta": meta,
    }


async def _safe_rollback(db: AsyncSession) -> None:
    """Clean the session after a failed run. A rollback error must not hide the first problem."""
    try:
        await db.rollback()
    except Exception:  # noqa: BLE001
        pass


async def conversation_count(db: AsyncSession, user: User) -> int:
    return int((await db.execute(select(func.count()).select_from(AssistantConversation).where(AssistantConversation.user_id == user.id))).scalar_one())
