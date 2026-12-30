from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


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
    pasted: bool = False
    content: str = Field(min_length=1, max_length=6000)
    timezone: str | None = None
    # Tasks the user attached: the question or plan is then only about these.
    task_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class ResumeIn(BaseModel):
    approved: bool
    edits: dict[str, Any] | None = None


class ApprovalOut(BaseModel):
    type: str = "approval_request"
    title: str
    summary: str
    actions: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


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


class CaptureOut(BaseModel):
    created: list[dict[str, Any]] = Field(default_factory=list)
    provider: str = "rules"
    used_ai: bool = False
    notes: list[str] = Field(default_factory=list)
