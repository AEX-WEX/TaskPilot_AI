"""Pydantic schemas used for structured LLM output and graph state.

The provider layer sends these classes to the model as a JSON schema, so field names, descriptions and
class docstrings are part of the prompt: changing one changes model behaviour. Notes for developers
must therefore be "#" comments. A valid shape does not make the content safe; the code using it still
checks ids, ranges and links.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# 0 = critical ... 3 = low, the same numbers as Task.priority.
Priority = Literal[0, 1, 2, 3]
RecurrenceFreq = Literal["daily", "weekdays", "weekly", "monthly", "yearly"]


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------

# One task as the model understood it. Dates stay as the user's own words (due_expression,
# source_phrase); our parser turns them into real dates, so the model never calculates one.
class ExtractedTaskDraft(BaseModel):
    title: str = Field(description="Concise imperative task title, at most 12 words, no trailing period.")
    description: str | None = Field(default=None, description="Extra detail worth keeping, or null.")
    link: str | None = Field(default=None, description="The web link to act on, such as the apply form, copied exactly from the user's text. Null if there is none.")
    source_phrase: str | None = Field(
        default=None,
        description="Exact fragment copied verbatim from the user's message that describes this task. Used to resolve dates.",
    )
    due_expression: str | None = Field(
        default=None,
        description="Exact date/time phrase copied verbatim from the user's message (e.g. 'tomorrow at 5pm', 'after three days'). Null when no deadline was stated.",
    )
    priority_hint: int | None = Field(default=None, description="Optional 0-3 priority hint (0 highest). Null if unsure.")
    priority_reason: str | None = Field(default=None, description="Short reason for the priority hint, or null.")
    estimate_minutes: int | None = Field(default=None, description="Estimated effort in minutes, or null.")
    tags: list[str] = Field(default_factory=list, description="Lowercase tags explicitly implied by the text.")
    depends_on_index: int | None = Field(
        default=None,
        description="Zero-based index of an EARLIER task in this list that this task depends on (e.g. a follow-up). Otherwise null.",
    )
    subtasks: list[str] = Field(default_factory=list, description="Concrete subtasks only if the user listed steps.")
    recurrence_freq: RecurrenceFreq | None = Field(default=None, description="Recurrence frequency if the task repeats.")
    recurrence_interval: int | None = Field(default=None, description="Recurrence interval in frequency units.")


class TaskExtraction(BaseModel):
    tasks: list[ExtractedTaskDraft] = Field(description="Every distinct actionable task found in the message.")


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

# The category chosen for one draft; index points into the list of tasks sent in the prompt.
class ClassificationItem(BaseModel):
    index: int = Field(description="Zero-based index of the task being classified.")
    category_slug: str = Field(description="Slug of the best matching category from the provided list.")
    confidence: float = Field(description="Confidence between 0 and 1.")
    reason: str | None = Field(default=None, description="Max 12 words.")


class ClassificationBatch(BaseModel):
    items: list[ClassificationItem]


# ---------------------------------------------------------------------------
# Priority assessment
# ---------------------------------------------------------------------------

class PriorityItem(BaseModel):
    index: int = Field(description="Zero-based index of the task being assessed.")
    priority: int = Field(description="0 = Critical, 1 = High, 2 = Medium, 3 = Low.")
    reason: str = Field(description="One sentence explaining the priority, grounded in the task and context.")


class PriorityAssessment(BaseModel):
    items: list[PriorityItem]


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

# One proposed change to the task list. Fields are shared by all action types, so most are optional.
# pipeline.sanitize_plan checks each action against the user's real tasks before it is shown.
class PlanAction(BaseModel):
    type: Literal["create_task", "update_task", "complete_task", "delete_task", "create_subtasks", "add_dependency"] = Field(
        description=(
            "create_task: add a new task. update_task: change fields of an existing task (task_id required). "
            "complete_task: mark an existing task done. delete_task: move an existing task to Trash. create_subtasks: add subtasks to an existing task. "
            "add_dependency: make task_id depend on depends_on_task_id."
        )
    )
    task_id: str | None = Field(default=None, description="UUID of the existing task this action targets.")
    depends_on_task_id: str | None = Field(default=None, description="UUID of the prerequisite task (add_dependency only).")
    title: str | None = Field(default=None, description="Title (create_task) or new title (update_task).")
    description: str | None = Field(default=None, description="Description for create_task or update_task.")
    link: str | None = Field(default=None, description="The web link to act on, such as the apply form, copied exactly from the user's text. Null if there is none.")
    priority: int | None = Field(default=None, description="0-3 priority for create_task or update_task.")
    # Unlike extraction, planning lets the model choose dates, because the user approves them first.
    due_at: str | None = Field(default=None, description="ISO-8601 due datetime with timezone (e.g. 2026-12-28T17:00:00+00:00).")
    estimate_minutes: int | None = Field(default=None, description="Effort estimate in minutes.")
    category_slug: str | None = Field(default=None, description="Category slug from the user's categories.")
    tags: list[str] = Field(default_factory=list)
    subtasks: list[str] = Field(default_factory=list, description="Subtask titles for create_subtasks.")
    recurrence_freq: RecurrenceFreq | Literal["none"] | None = Field(
        default=None, description="create_task or update_task: how often the task repeats. 'none' stops an existing task from repeating."
    )
    after_action: int | None = Field(default=None, description="create_task only: zero-based index of an earlier create_task that must be done first.")
    reason: str | None = Field(default=None, description="Why this action helps, one short sentence.")


# Answer of the planning step ("Plan my day"). Also the common input format of sanitize_plan.
class PlanProposal(BaseModel):
    title: str = Field(description="Short title of the plan, e.g. 'Plan for today'.")
    summary: str = Field(description="2-4 sentence summary of the approach. Plain text or simple markdown.")
    actions: list[PlanAction] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# Answer of pipeline.summarize_post.
class PostSummary(BaseModel):
    """What a task needs to keep from a long pasted text."""
    description: str = Field(description="Short summary in your own words.")
    link: str | None = Field(default=None, description="The web link to act on, such as the apply form, copied exactly from the user's text. Null if there is none.")


# Answer of the propose_changes node, for chat messages that change the task list. The model sees short
# ids like T12 in place of UUIDs, and the node converts them back.
class ChangeRequest(BaseModel):
    """What the assistant wants to do about a chat message. Nothing here runs without approval."""
    reply: str = Field(description="One or two short sentences to the user.")
    actions: list[PlanAction] = Field(default_factory=list)
    delete_task_ids: list[str] = Field(default_factory=list, description="Ids of existing tasks to move to Trash.")


# ---------------------------------------------------------------------------
# Email drafting
# ---------------------------------------------------------------------------

# Email written by the model. It is only saved as a draft; sending needs a separate approval.
class EmailDraftContent(BaseModel):
    to_email: str | None = Field(default=None, description="Recipient email if known, otherwise null.")
    subject: str = Field(description="Email subject line.")
    body: str = Field(description="Complete, ready-to-review email body. No placeholders like [Company] unless facts are unknown.")


# ---------------------------------------------------------------------------
# Job description parsing
# ---------------------------------------------------------------------------

# Job details read from a pasted description. pipeline.extract_jd_deterministic returns the same type,
# so app/services/jobs.py can fill the model's gaps from it.
class JDExtraction(BaseModel):
    company: str | None = None
    role: str | None = None
    location: str | None = None
    recruiter_name: str | None = None
    recruiter_email: str | None = None
    application_link: str | None = None
    summary: str | None = Field(default=None, description="Two-sentence summary of the role.")
    skills: list[str] = Field(default_factory=list, description="Key skills/requirements, max 12.")
    suggested_follow_up_days: int | None = Field(default=None, description="Days to wait before following up (3-7 typical).")
    notes: str | None = Field(default=None, description="Useful notes extracted from the description.")


# ---------------------------------------------------------------------------
# Summaries
# ---------------------------------------------------------------------------

# Text of the progress summary written by app/services/analytics.py.
class SummaryContent(BaseModel):
    title: str
    summary: str
