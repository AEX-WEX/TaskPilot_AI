"""Task tables: categories, tags, tasks, dependencies, attachments, history and search vectors.

Every table has the owner's ``user_id``, except the two link tables. Deleting a user
removes all their rows.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, JSONType, TimestampMixin, TrashMixin, UUIDPk, Vector384, utcnow

# Many-to-many link between tasks and tags.
task_tags = Table(
    "task_tags",
    Base.metadata,
    Column("task_id", ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
)


# A user's category. The rule engine uses keywords to choose a category and base_weight to score priority.
class Category(Base, UUIDPk, TimestampMixin):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("user_id", "slug", name="uq_categories_user_slug"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    color: Mapped[str] = mapped_column(String(16), default="#7A756B", nullable=False)
    keywords: Mapped[list] = mapped_column(JSONType, default=list)
    # True for the default categories that every new account gets.
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    base_weight: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# normalized is the lower-case name, so "Work" and "work" are one tag.
class Tag(Base, UUIDPk):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("user_id", "normalized", name="uq_tags_user_normalized"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# A task or, when parent_id is set, a subtask. Only one level of subtasks is allowed.
class Task(Base, UUIDPk, TimestampMixin, TrashMixin):
    __tablename__ = "tasks"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False, index=True)

    # category_source says who chose the category. With category_override the user did, and automatic
    # classification leaves it alone. The priority fields below work the same way.
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    category_source: Mapped[str] = mapped_column(String(16), default="default", nullable=False)
    category_override: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # 0 (critical) to 3 (low). The score, explanation and factors come from the rule engine.
    priority: Mapped[int] = mapped_column(Integer, default=2, nullable=False, index=True)
    priority_source: Mapped[str] = mapped_column(String(16), default="rule", nullable=False)
    priority_override: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    priority_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    priority_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority_factors: Mapped[list | None] = mapped_column(JSONType, nullable=True)
    # Used instead of the rule priority, unless the user set one by hand.
    ai_suggested_priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_priority_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Only a proposal: it becomes due_at when the user accepts it.
    suggested_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suggested_due_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    estimate_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recurrence: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    link: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Streak before this occurrence, see app.services.recurrence.
    streak_state: Mapped[dict | None] = mapped_column(JSONType, nullable=True)

    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # Manual order within the list, or within the parent for subtasks.
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    job_application_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # The finished occurrence that created this one. It prevents a second copy of the next occurrence.
    recurrence_parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(16), default="manual", nullable=False)
    # Includes "original_text": what the user typed or pasted, kept when the description is a summary.
    ai_meta: Mapped[dict | None] = mapped_column(JSONType, nullable=True)

    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Loaded together with the task: async sessions cannot load relations later, on first use.
    category: Mapped[Category | None] = relationship("Category", lazy="joined")
    tags: Mapped[list[Tag]] = relationship("Tag", secondary=task_tags, lazy="selectin")
    attachments: Mapped[list["Attachment"]] = relationship(
        "Attachment",
        back_populates="task",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="Attachment.created_at",
    )


# task_id cannot start until depends_on_task_id is done. The service refuses circular chains.
class TaskDependency(Base):
    __tablename__ = "task_dependencies"

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    depends_on_task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# An uploaded file of a task or a job application. Files in the document library belong to neither.
class Attachment(Base, UUIDPk):
    __tablename__ = "attachments"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True, index=True
    )
    job_application_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_applications.id", ondelete="CASCADE"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    # Path inside the upload folder. The file has a random name there; filename is the name shown to the user.
    stored_path: Mapped[str] = mapped_column(String(500), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream", nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="other", nullable=False)
    # Plain text of the file, used for example as resume facts in email drafts.
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    task: Mapped[Task | None] = relationship("Task", back_populates="attachments")


# History of a task. task_title is a copy, so the entry still makes sense after the task is deleted.
class TaskActivity(Base, UUIDPk):
    __tablename__ = "task_activity"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    task_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


# Vector of the task text for search by meaning. content_hash shows whether the text has changed.
class TaskEmbedding(Base, UUIDPk):
    __tablename__ = "task_embeddings"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), unique=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list | None] = mapped_column(Vector384, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True)
