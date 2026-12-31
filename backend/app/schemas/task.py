"""Request and response shapes for tasks, categories, tags and attachments.

The input schemas also clean the values, so the services can rely on tidy titles, tags and links. In
the ``...Update`` schemas only the fields that were sent are changed.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.links import normalize_link

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str = ""
    color: str
    keywords: list[str] = Field(default_factory=list)
    is_system: bool = False
    base_weight: int = 4
    sort_order: int = 0


# completion_rate is between 0 and 1. Archived tasks are not counted.
class CategoryWithStatsOut(CategoryOut):
    active_count: int = 0
    completed_count: int = 0
    overdue_count: int = 0
    total_count: int = 0
    completion_rate: float = 0.0


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=400)
    color: str = "#7A756B"
    keywords: list[str] = Field(default_factory=list, max_length=40)
    base_weight: int = Field(default=6, ge=1, le=12)

    @field_validator("color")
    @classmethod
    def check_color(cls, v: str) -> str:
        if not HEX_COLOR.match(v):
            raise ValueError("Color must be a hex value like #D9482B")
        return v

    @field_validator("keywords")
    @classmethod
    def clean_keywords(cls, v: list[str]) -> list[str]:
        """Lower-case the keywords, drop empty ones and duplicates, and keep at most 40."""
        seen: list[str] = []
        for k in v:
            k = k.strip().lower()[:60]
            if k and k not in seen:
                seen.append(k)
        return seen[:40]


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=400)
    color: str | None = None
    keywords: list[str] | None = None
    base_weight: int | None = Field(default=None, ge=1, le=12)

    @field_validator("color")
    @classmethod
    def check_color(cls, v: str | None) -> str | None:
        if v is not None and not HEX_COLOR.match(v):
            raise ValueError("Color must be a hex value like #D9482B")
        return v

    @field_validator("keywords")
    @classmethod
    def clean_keywords(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        out: list[str] = []
        for k in v:
            k = k.strip().lower()[:60]
            if k and k not in out:
                out.append(k)
        return out[:40]


class TagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str


class AttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    kind: str
    created_at: datetime
    task_id: uuid.UUID | None = None
    job_application_id: uuid.UUID | None = None


class SubtaskOut(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    priority: int
    due_at: datetime | None = None
    position: int = 0
    created_at: datetime
    completed_at: datetime | None = None


# Short form of a linked task, for the "depends on" and "blocks" lists.
class DependencyRef(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    due_at: datetime | None = None
    priority: int | None = None


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID | None = None
    action: str
    detail: str | None = None
    meta: dict[str, Any] | None = None
    created_at: datetime


# Repeat rule: every ``interval`` days, weeks, and so on. days is for weekly rules (0 = Monday).
class RecurrenceIn(BaseModel):
    freq: Literal["daily", "weekdays", "weekly", "monthly", "yearly"]
    interval: int = Field(default=1, ge=1, le=365)
    days: list[int] = Field(default_factory=list)
    until: datetime | None = None

    @field_validator("days")
    @classmethod
    def check_days(cls, v: list[int]) -> list[int]:
        out = sorted({int(d) for d in v if 0 <= int(d) <= 6})
        return out


# Without a category or priority the rule engine chooses one. A value that is sent counts as the user's
# choice.
class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=6000)
    link: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=50000)
    category_id: uuid.UUID | None = None
    priority: int | None = Field(default=None, ge=0, le=3)
    due_at: datetime | None = None
    estimate_minutes: int | None = Field(default=None, ge=1, le=100000)
    tags: list[str] = Field(default_factory=list)
    parent_id: uuid.UUID | None = None
    depends_on: list[uuid.UUID] = Field(default_factory=list)
    recurrence: RecurrenceIn | None = None
    job_application_id: uuid.UUID | None = None

    @field_validator("link")
    @classmethod
    def clean_link(cls, v: str | None) -> str | None:
        """Tidy the address. An empty one becomes None, and anything that is not a web address is refused."""
        if not (v or "").strip():
            return None
        link = normalize_link(v)
        if link is None:
            raise ValueError("Enter a web address, for example https://example.com/apply")
        return link

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title is required")
        return v

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, v: list[str]) -> list[str]:
        """Tidy the names and drop duplicates, ignoring upper and lower case. At most 20 tags."""
        out: list[str] = []
        for t in v:
            t = " ".join(t.strip().split())[:32]
            if t and t.lower() not in [x.lower() for x in out]:
                out.append(t)
        return out[:20]


# Sending null clears fields such as due_at. Leaving the field out keeps its value.
class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=6000)
    link: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=50000)
    category_id: uuid.UUID | None = None
    priority: int | None = Field(default=None, ge=0, le=3)
    due_at: datetime | None = None
    estimate_minutes: int | None = Field(default=None, ge=1, le=100000)
    tags: list[str] | None = None
    recurrence: RecurrenceIn | None = None
    depends_on: list[uuid.UUID] | None = None

    @field_validator("link")
    @classmethod
    def clean_link(cls, v: str | None) -> str | None:
        if not (v or "").strip():
            return None
        link = normalize_link(v)
        if link is None:
            raise ValueError("Enter a web address, for example https://example.com/apply")
        return link

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title cannot be empty")
        return v

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        out: list[str] = []
        for t in v:
            t = " ".join(t.strip().split())[:32]
            if t and t.lower() not in [x.lower() for x in out]:
                out.append(t)
        return out[:20]


# The full task. Built by ``serialize_tasks`` in the tasks service, which adds the calculated fields.
class TaskOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None = None
    link: str | None = None
    notes: str | None = None
    status: str
    priority: int
    priority_code: str
    priority_label: str
    priority_source: str
    priority_override: bool
    priority_score: int | None = None
    priority_explanation: str | None = None
    priority_factors: list[dict[str, Any]] | None = None
    # Kept apart from priority, so the UI can show both the final value and the AI's suggestion.
    ai_suggested_priority: int | None = None
    ai_priority_reason: str | None = None
    suggested_due_at: datetime | None = None
    suggested_due_reason: str | None = None
    due_at: datetime | None = None
    estimate_minutes: int | None = None
    recurrence: dict[str, Any] | None = None
    streak: dict[str, int] | None = None  # {"current", "best"}, repeating tasks only
    category: CategoryOut | None = None
    category_source: str = "default"
    category_override: bool = False
    tags: list[TagOut] = Field(default_factory=list)
    parent_id: uuid.UUID | None = None
    position: int = 0
    job_application_id: uuid.UUID | None = None
    job_application: dict[str, Any] | None = None
    recurrence_parent_id: uuid.UUID | None = None
    source: str = "manual"
    ai_meta: dict[str, Any] | None = None
    completed_at: datetime | None = None
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    is_overdue: bool = False
    depends_on: list[DependencyRef] = Field(default_factory=list)
    blocks: list[DependencyRef] = Field(default_factory=list)
    # True while a task in depends_on is not completed yet.
    blocked: bool = False
    subtasks: list[SubtaskOut] = Field(default_factory=list)
    subtask_counts: dict[str, int] = Field(default_factory=lambda: {"done": 0, "total": 0})
    attachments: list[AttachmentOut] = Field(default_factory=list)
    # None in lists; only filled when a single task is requested.
    activity: list[ActivityOut] | None = None


class TaskListOut(BaseModel):
    items: list[TaskOut]
    total: int


# "priority", "category" and "due" need a value, which BulkIn in routes/tasks.py adds.
class TaskBulkIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["complete", "restore", "archive", "unarchive", "delete", "priority", "category", "due", "today", "tomorrow"]

    @model_validator(mode="after")
    def check(self):
        """Accepts everything. The service checks that the action has its value."""
        return self


# The ids in their new order.
class TaskReorderIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)


class TaskSuggestionUpdateIn(BaseModel):
    pass
