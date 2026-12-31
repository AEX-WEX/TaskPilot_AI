"""Request and response shapes for job applications, documents, email drafts and Gmail.

In the ``...Update`` schemas only the fields that were sent are changed.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.enums import JOB_STAGES


class JobEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    from_stage: str | None = None
    to_stage: str | None = None
    note: str | None = None
    meta: dict[str, Any] | None = None
    created_at: datetime


class AttachmentRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    kind: str
    created_at: datetime


# defaults maps "resume" and "cover_letter" to the id of the default file.
class DocumentLibraryOut(BaseModel):
    items: list[AttachmentRef]
    defaults: dict[str, uuid.UUID]


# Edited document text, saved as a new file.
class DocumentVersionIn(BaseModel):
    format: Literal["docx", "pdf"] = "docx"
    name: str = Field(min_length=1, max_length=180)
    text: str = Field(min_length=1, max_length=60000)


class JobApplicationCreate(BaseModel):
    # Library files to copy into the application. Leave it out to use the defaults; null for a kind means no
    # file.
    document_selection: dict[Literal["resume", "cover_letter"], uuid.UUID | None] | None = None
    original_text: str | None = Field(default=None, max_length=40000)
    company: str = Field(min_length=1, max_length=200)
    role: str = Field(min_length=1, max_length=200)
    stage: str = "to_apply"
    recruiter_name: str | None = Field(default=None, max_length=160)
    recruiter_email: EmailStr | None = None
    job_description: str | None = Field(default=None, max_length=40000)
    application_link: str | None = Field(default=None, max_length=1000)
    location: str | None = Field(default=None, max_length=160)
    applied_at: datetime | None = None
    follow_up_at: datetime | None = None
    interview_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=20000)
    source: str = "manual"
    ai_meta: dict[str, Any] | None = None

    @field_validator("stage")
    @classmethod
    def check_stage(cls, v: str) -> str:
        if v not in JOB_STAGES:
            raise ValueError("Unknown application stage")
        return v

    @field_validator("company", "role")
    @classmethod
    def clean(cls, v: str) -> str:
        """Collapse repeated spaces and refuse values that contain only spaces."""
        v = " ".join(v.split())
        if not v:
            raise ValueError("This field is required")
        return v


class JobApplicationUpdate(BaseModel):
    company: str | None = Field(default=None, min_length=1, max_length=200)
    role: str | None = Field(default=None, min_length=1, max_length=200)
    stage: str | None = None
    recruiter_name: str | None = Field(default=None, max_length=160)
    recruiter_email: EmailStr | None = None
    job_description: str | None = Field(default=None, max_length=40000)
    application_link: str | None = Field(default=None, max_length=1000)
    location: str | None = Field(default=None, max_length=160)
    applied_at: datetime | None = None
    follow_up_at: datetime | None = None
    interview_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=20000)

    @field_validator("stage")
    @classmethod
    def check_stage(cls, v: str | None) -> str | None:
        if v is not None and v not in JOB_STAGES:
            raise ValueError("Unknown application stage")
        return v


class JobStageUpdate(BaseModel):
    stage: str
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("stage")
    @classmethod
    def check_stage(cls, v: str) -> str:
        if v not in JOB_STAGES:
            raise ValueError("Unknown application stage")
        return v


# Built by ``serialize_jobs`` in the jobs service, which adds the calculated fields.
class JobApplicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company: str
    role: str
    stage: str
    stage_label: str
    recruiter_name: str | None = None
    recruiter_email: str | None = None
    job_description: str | None = None
    application_link: str | None = None
    location: str | None = None
    applied_at: datetime | None = None
    follow_up_at: datetime | None = None
    interview_at: datetime | None = None
    notes: str | None = None
    position: int = 0
    source: str = "manual"
    created_at: datetime
    updated_at: datetime
    events: list[JobEventOut] = Field(default_factory=list)
    original_text: str | None = None
    resume: AttachmentRef | None = None
    linked_tasks_count: int = 0
    follow_up_overdue: bool = False


# stage_counts covers all applications, not only the filtered ones in items.
class JobListOut(BaseModel):
    items: list[JobApplicationOut]
    total: int
    stage_counts: dict[str, int] = Field(default_factory=dict)


class JDExtractIn(BaseModel):
    text: str = Field(min_length=20, max_length=40000)


# Details found in a pasted job ad. provider is "rules" when no AI model was used.
class JDExtractOut(BaseModel):
    company: str | None = None
    role: str | None = None
    recruiter_name: str | None = None
    recruiter_email: str | None = None
    application_link: str | None = None
    location: str | None = None
    summary: str | None = None
    skills: list[str] = Field(default_factory=list)
    suggested_follow_up_days: int | None = None
    notes: str | None = None
    provider: str = "rules"
    used_ai: bool = False
    model: str | None = None
    errors: list[dict[str, Any]] = Field(default_factory=list)


class EmailGenerateIn(BaseModel):
    purpose: str = Field(default="application", max_length=40)
    tone: str = Field(default="professional", max_length=40)
    instructions: str | None = Field(default=None, max_length=2000)
    task_id: uuid.UUID | None = None


class EmailDraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_application_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    to_email: str | None = None
    subject: str
    body: str
    purpose: str | None = None
    status: str
    provider: str | None = None
    sent_at: datetime | None = None
    message_id: str | None = None
    error: str | None = None
    generated_by: str | None = None
    created_at: datetime
    updated_at: datetime


class EmailDraftUpdate(BaseModel):
    to_email: EmailStr | None = None
    subject: str | None = Field(default=None, max_length=400)
    body: str | None = Field(default=None, max_length=40000)


# confirm must be true or nothing is sent. mark_task_done also completes the task linked to the draft.
class EmailSendIn(BaseModel):
    attachment_ids: list[uuid.UUID] = Field(default_factory=list, max_length=30)
    confirm: bool = False
    mark_task_done: bool = True


# configured: the server has a Google OAuth client. connected: this user has linked an account.
class GmailStatusOut(BaseModel):
    configured: bool
    connected: bool
    email: str | None = None
    can_connect: bool = False
