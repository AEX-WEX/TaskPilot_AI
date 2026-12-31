"""Job application tables: applications, their history, default documents, email drafts and Gmail tokens.

Uploaded files are stored as ``Attachment`` rows, see models/task.py.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, JSONType, TimestampMixin, TrashMixin, UUIDPk, utcnow


# One application on the job board. follow_up_at and interview_at create reminders.
class JobApplication(Base, UUIDPk, TimestampMixin, TrashMixin):
    __tablename__ = "job_applications"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(200), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), default="to_apply", nullable=False, index=True)
    recruiter_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    recruiter_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    job_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    application_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[str | None] = mapped_column(String(160), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    interview_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Manual order on the board.
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="manual", nullable=False)
    # Includes "original_text": the job ad exactly as the user pasted it.
    ai_meta: Mapped[dict | None] = mapped_column(JSONType, nullable=True)

    events: Mapped[list["JobApplicationEvent"]] = relationship(
        "JobApplicationEvent",
        back_populates="application",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="JobApplicationEvent.created_at",
    )


# History of an application: stage changes, notes, uploads and sent emails.
class JobApplicationEvent(Base, UUIDPk):
    __tablename__ = "job_application_events"

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_applications.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    application: Mapped[JobApplication] = relationship("JobApplication", back_populates="events")


# The library document that is copied into new applications. One per user and kind (resume or cover letter).
class DocumentDefault(Base):
    __tablename__ = "job_document_defaults"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), primary_key=True)
    attachment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("attachments.id", ondelete="CASCADE"))


# An email written by the AI or a template, which the user can edit. It is only sent after the user confirms.
class EmailDraft(Base, UUIDPk, TimestampMixin):
    __tablename__ = "email_drafts"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # SET NULL: the email stays in the history when its job or task is deleted for good.
    job_application_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    to_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    subject: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    purpose: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    # How it was sent ("gmail").
    provider: Mapped[str | None] = mapped_column(String(24), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Id that Gmail gave to the sent message.
    message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Why the last attempt to send failed.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "provider:model", or "rules:rules" for the built-in template.
    generated_by: Mapped[str | None] = mapped_column(String(80), nullable=True)


# One connected Gmail account per user. Tokens are encrypted before they are saved.
class GmailCredential(Base):
    __tablename__ = "gmail_credentials"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    access_token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
