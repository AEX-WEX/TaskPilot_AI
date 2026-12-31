"""AI assistant (/assistant): conversations, replies, plan approval and quick capture.

Chat turns run the LangGraph workflow through ``app.services.assistant``. Changes that the
assistant proposes are only applied after the user approves them in ``resume_conversation``.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.pipeline import run_capture
from app.api.deps import get_current_user
from app.core.db import get_db
from app.core.errors import BadRequestError
from app.models.user import User
from app.schemas.assistant import (
    CaptureIn,
    CaptureOut,
    ConversationCreateIn,
    ConversationDetailOut,
    ConversationOut,
    MessageSendIn,
    MessageSendOut,
    ResumeIn,
)
from app.services import assistant as assistant_service

router = APIRouter(prefix="/assistant", tags=["assistant"])


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await assistant_service.list_conversations(db, user)


@router.post("/conversations", response_model=ConversationDetailOut, status_code=201)
async def create_conversation(data: ConversationCreateIn | None = None, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    conv = await assistant_service.create_conversation(db, user, data.title if data else None)
    return await assistant_service.conversation_detail(db, user, conv)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
async def get_conversation(conversation_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    conv = await assistant_service.get_conversation_or_404(db, user, conversation_id)
    return await assistant_service.conversation_detail(db, user, conv)


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut)
async def rename_conversation(conversation_id: uuid.UUID, body: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    conv = await assistant_service.get_conversation_or_404(db, user, conversation_id)
    title = str(body.get("title") or "")
    if not title.strip():
        raise BadRequestError("Title cannot be empty.")
    conv = await assistant_service.rename_conversation(db, user, conv, title)
    # The list builds the preview and message count, so reuse it for the reply.
    items = await assistant_service.list_conversations(db, user)
    for c in items:
        if c.id == conv.id:
            return c
    # The list is limited to recent conversations, so an old one may be missing. Return it without the extras.
    return ConversationOut(id=conv.id, title=conv.title, created_at=conv.created_at, updated_at=conv.updated_at)


# Also deletes the saved graph state, so a waiting approval cannot be resumed later.
@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    conv = await assistant_service.get_conversation_or_404(db, user, conversation_id)
    await assistant_service.delete_conversation(db, user, conv)


# Runs one chat turn and waits for the full reply. Returns 409 while an earlier reply is in progress.
@router.post("/conversations/{conversation_id}/messages", response_model=MessageSendOut)
async def send_message(conversation_id: uuid.UUID, data: MessageSendIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    conv = await assistant_service.get_conversation_or_404(db, user, conversation_id)
    return await assistant_service.send_message(db, user, conv, data.content, timezone=data.timezone, task_ids=data.task_ids, pasted=data.pasted)


# Cancels the reply in progress. "stopped" is false when nothing was running.
@router.post("/conversations/{conversation_id}/stop")
async def stop_message(conversation_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    conv = await assistant_service.get_conversation_or_404(db, user, conversation_id)
    return {"stopped": assistant_service.stop_reply(conv.id)}


# The user's answer to a proposed plan: approve (with optional edits) or reject. This is the step that changes
# tasks. Fails with 400 when nothing is waiting for approval.
@router.post("/conversations/{conversation_id}/resume", response_model=MessageSendOut)
async def resume_conversation(conversation_id: uuid.UUID, data: ResumeIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    conv = await assistant_service.get_conversation_or_404(db, user, conversation_id)
    return await assistant_service.resume_conversation(db, user, conv, approved=data.approved, edits=data.edits)


# Turns free text into tasks right away, without a conversation or an approval step. Uses the AI model and
# falls back to the built-in rules. "pasted" marks copied text, such as a job ad or email.
@router.post("/capture", response_model=CaptureOut)
async def quick_capture(data: CaptureIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # Dates like "tomorrow" depend on the timezone, so also remember the browser's one on the user. It is
    # saved together with the new tasks.
    if data.timezone:
        user.timezone = data.timezone
    tasks, _serialized, meta = await run_capture(db, user, data.text, tz_name=data.timezone or user.timezone, use_ai=True, source="nl", pasted=data.pasted)
    return CaptureOut(
        created=_serialized,
        provider=meta.get("provider", "rules"),
        used_ai=bool(meta.get("used_ai")),
        notes=list(meta.get("notes") or []),
    )


# Fixed starter prompts that the chat shows as buttons.
@router.get("/suggestions")
async def command_suggestions(user: User = Depends(get_current_user)):
    return {
        "items": [
            {"label": "Plan my day", "prompt": "Plan my day", "kind": "plan"},
            {"label": "What's overdue?", "prompt": "What's overdue?", "kind": "query"},
            {"label": "Summarize my week", "prompt": "Give me an overview of my tasks", "kind": "query"},
            {"label": "What should I focus on?", "prompt": "What should I focus on today?", "kind": "query"},
            {"label": "Draft a follow-up email", "prompt": "Draft a follow-up email to the recruiter", "kind": "email"},
        ]
    }
