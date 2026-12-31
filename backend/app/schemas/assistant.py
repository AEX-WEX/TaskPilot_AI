"""Request and response shapes for the assistant: conversations, messages, approvals and capture."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


# One row in the chat list. preview is the start of the last assistant reply.
class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    last_message_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    preview: str | None = None
    message_count: int = 0


class ConversationCreateIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class MessageOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str
    content: str
    meta: dict[str, Any] | None = None
    created_at: datetime


class MessageSendIn(BaseModel):
    # True when the text was pasted, so it is handled as one job ad, email or article and not as a to-do list.
    pasted: bool = False
    content: str = Field(min_length=1, max_length=6000)
    timezone: str | None = None
    # Tasks the user attached: the question or plan is then only about these.
    task_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


# The user's decision on a proposed plan. edits holds changes made before approving.
class ResumeIn(BaseModel):
    approved: bool
    edits: dict[str, Any] | None = None


# Shape of a pending approval, for reference. The responses below send it as a plain dict.
class ApprovalOut(BaseModel):
    type: str = "approval_request"
    title: str
    summary: str
    actions: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# The user's message and the reply. pending_approval is set when the assistant waits for a decision.
class MessageSendOut(BaseModel):
    conversation_id: uuid.UUID
    messages: list[MessageOut]
    pending_approval: dict[str, Any] | None = None
    meta: dict[str, Any] | None = None


class ConversationDetailOut(BaseModel):
    id: uuid.UUID
    title: str
    messages: list[MessageOut]
    pending_approval: dict[str, Any] | None = None
    created_at: datetime
    last_message_at: datetime | None = None


class CaptureIn(BaseModel):
    pasted: bool = False
    text: str = Field(min_length=2, max_length=6000)
    timezone: str | None = None


# Tasks created by quick capture. provider is "rules" when no AI model was used.
class CaptureOut(BaseModel):
    created: list[dict[str, Any]] = Field(default_factory=list)
    provider: str = "rules"
    used_ai: bool = False
    notes: list[str] = Field(default_factory=list)
