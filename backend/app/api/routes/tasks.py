"""Tasks (/tasks): lists, create and edit, status changes, subtasks, dependencies and attachments.

Thin routes over ``app.services.tasks``. ``get_task_or_404`` checks that the task belongs to the user
and is not in the trash. Most routes return the full task, so the UI can update without a second
request.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import pipeline
from app.api.deps import get_current_user
from app.core.db import get_db
from app.core.errors import BadRequestError, NotFoundError, ProviderUnavailableError
from app.llm_providers.base import ProviderChainError
from app.models.task import Attachment, Task, TaskActivity
from app.models.user import User
from app.schemas.task import AttachmentOut, TaskBulkIn, TaskCreate, TaskListOut, TaskOut, TaskReorderIn, TaskUpdate
from app.services import attachments as attachment_service
from app.services import tasks as task_service

router = APIRouter(prefix="/tasks", tags=["tasks"])


# Adds the value that the "priority", "category" and "due" bulk actions need.
class BulkIn(TaskBulkIn):
    priority: int | None = None
    category_id: uuid.UUID | None = None
    due_at: datetime | None = None


# Makes priority required. The route reads only this field and ignores the others.
class PriorityIn(TaskUpdate):
    priority: int


# ---------------------------------------------------------------------------
# Paths like /bulk must be declared before /{task_id}, or FastAPI would read them as a task id.
# Static paths first
# ---------------------------------------------------------------------------

# view picks the page (inbox, today, upcoming, ...); the other filters narrow it further.
@router.get("", response_model=TaskListOut)
async def list_tasks(
    view: str = Query("all"),
    status: str | None = None,
    category_id: uuid.UUID | None = None,
    category: str | None = None,
    priority: str | None = None,
    tag: str | None = None,
    search: str | None = None,
    sort: str | None = None,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await task_service.list_tasks(
        db, user, view=view, status=status, category_id=category_id, category=category,
        priority=priority, tag=tag, search=search, sort=sort, limit=limit, offset=offset,
    )


async def _summarize(db: AsyncSession, user: User, task: Task) -> Task:
    # Prefer the stored original, so a second run does not summarise the summary.
    """Replace a pasted text in the description with a short AI summary, and keep the text itself in
    ``ai_meta``. Commits. Raises ProviderChainError when no model can answer.
    """
    text = (task.ai_meta or {}).get("original_text") or task.description
    if not (text or "").strip():
        raise BadRequestError("There is no text to summarise.")
    description, link = await pipeline.summarize_post(db, user, task.title, text)
    changes = {"description": description or text}
    # Never replace a link that is already set.
    if link and not task.link:
        changes["link"] = link
    # Assign a new dict: SQLAlchemy does not notice changes made inside a JSON value.
    if not (task.ai_meta or {}).get("original_text"):
        task.ai_meta = {**(task.ai_meta or {}), "original_text": text}
    return await task_service.update_task(db, user, task, TaskUpdate(**changes))


# Creates a task. When the description is a long pasted text, it is summarised by the AI model as well.
@router.post("", response_model=TaskOut, status_code=201)
async def create_task(data: TaskCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # Saved first, so the task is kept even if the summary fails.
    task = await task_service.create_task(db, user, data)
    if pipeline.looks_like_pasted_post(data.description or ""):
        try:
            task = await _summarize(db, user, task)
        except ProviderChainError:
            pass  # no model right now: the pasted text stays as the description
    return await task_service.serialize_task(db, user.id, task)


# Saves a manual order after drag and drop. Unknown ids are skipped.
@router.post("/reorder")
async def reorder_tasks(data: TaskReorderIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    updated = await task_service.reorder_tasks(db, user, data.ids)
    return {"updated": updated}


# Applies one action to many tasks. The timezone decides what "today" and "tomorrow" mean.
@router.post("/bulk")
async def bulk_tasks(data: BulkIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    affected = await task_service.bulk_action(
        db, user, data, priority=data.priority, category_id=data.category_id, due_at=data.due_at, tz=user.timezone,
    )
    return {"affected": affected, "action": data.action}


# Moves all finished tasks to the trash.
@router.post("/clear-completed")
async def clear_completed(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    deleted = await task_service.clear_completed(db, user)
    return {"deleted": deleted}


# Sends the file after checking that it belongs to the user. Always as a download, so an uploaded file is
# never opened as a page of this site.
@router.get("/attachments/{attachment_id}/download")
async def download_attachment(attachment_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    att = await attachment_service.get_attachment_or_404(db, user, attachment_id)
    path = attachment_service.resolve_file(att)
    return FileResponse(
        path,
        media_type=att.content_type or "application/octet-stream",
        filename=att.filename,
        # filename* with percent-encoding keeps names with non-English letters correct.
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(att.filename)}"},
    )


# Deletes the database row and the file on disk. This cannot be undone.
@router.delete("/attachments/{attachment_id}", status_code=204)
async def delete_attachment(attachment_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    att = await attachment_service.get_attachment_or_404(db, user, attachment_id)
    await attachment_service.delete_attachment(db, user, att)


# Latest history entries over all tasks. task_title is a stored copy, so it also works for deleted tasks.
@router.get("/activity/recent")
async def recent_activity(limit: int = Query(40, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = list(
        (await db.execute(select(TaskActivity).where(TaskActivity.user_id == user.id).order_by(TaskActivity.created_at.desc()).limit(limit))).scalars().all()
    )
    return {
        "items": [
            {
                "id": str(a.id), "task_id": str(a.task_id) if a.task_id else None, "task_title": a.task_title,
                "action": a.action, "detail": a.detail, "meta": a.meta,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in rows
        ]
    }


# ---------------------------------------------------------------------------
# Per-task paths
# ---------------------------------------------------------------------------

# One task with its history (include_activity).
@router.get("/{task_id}", response_model=TaskOut)
async def get_task(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


# Changes only the fields that were sent. Setting a priority or category here marks it as the user's choice,
# so the automatic rules no longer change it.
@router.patch("/{task_id}", response_model=TaskOut)
async def update_task(task_id: uuid.UUID, data: TaskUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.update_task(db, user, task, data)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


# Moves the task and its subtasks to the trash.
@router.delete("/{task_id}", status_code=204)
async def delete_task(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    await task_service.delete_task(db, user, task)


# For a repeating task this also creates the next occurrence.
@router.post("/{task_id}/complete", response_model=TaskOut)
async def complete_task(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.complete_task(db, user, task)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


# Reopens a completed task. To bring a task back from the trash, see routes/trash.py.
@router.post("/{task_id}/restore", response_model=TaskOut)
async def restore_task(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.restore_task(db, user, task)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


@router.post("/{task_id}/archive", response_model=TaskOut)
async def archive_task(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.archive_task(db, user, task)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


@router.post("/{task_id}/unarchive", response_model=TaskOut)
async def unarchive_task(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.unarchive_task(db, user, task)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


@router.post("/{task_id}/duplicate", response_model=TaskOut, status_code=201)
async def duplicate_task(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    clone = await task_service.duplicate_task(db, user, task)
    return await task_service.serialize_task(db, user.id, clone)


# Sets the priority by hand. It then stays fixed until the override is removed.
@router.post("/{task_id}/priority-override", response_model=TaskOut)
async def override_priority(task_id: uuid.UUID, data: PriorityIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.update_task(db, user, task, TaskUpdate(priority=data.priority))
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


# Removes the manual priority and calculates it again.
@router.delete("/{task_id}/priority-override", response_model=TaskOut)
async def reset_priority(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.reset_priority_override(db, user, task)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


@router.post("/{task_id}/summarize", response_model=TaskOut)
async def summarize_task(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Replace a pasted text in the description with a short summary. The text itself is kept as context."""
    task = await task_service.get_task_or_404(db, user, task_id)
    try:
        task = await _summarize(db, user, task)
    except ProviderChainError as exc:
        raise ProviderUnavailableError("No AI model could write a summary right now. Try again in a moment.") from exc
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


# Uses the deadline that TaskPilot suggested. A suggestion never changes the due date by itself.
@router.post("/{task_id}/suggested-due/accept", response_model=TaskOut)
async def accept_suggested_due(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.accept_suggested_due(db, user, task)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


@router.post("/{task_id}/suggested-due/dismiss", response_model=TaskOut)
async def dismiss_suggested_due(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    task = await task_service.dismiss_suggested_due(db, user, task)
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


# Replaces the full list of tasks that must be done first. Circular chains are refused with 409.
@router.put("/{task_id}/dependencies", response_model=TaskOut)
async def set_dependencies(task_id: uuid.UUID, body: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    raw = body.get("depends_on") or []
    try:
        dep_ids = [uuid.UUID(str(x)) for x in raw]
    except Exception as exc:  # noqa: BLE001
        raise BadRequestError("depends_on must be a list of task ids.") from exc
    task = await task_service.update_task(db, user, task, TaskUpdate(depends_on=dep_ids))
    return await task_service.serialize_task(db, user.id, task, include_activity=True)


# The parent comes from the URL and replaces any parent_id in the body. Only one level is allowed.
@router.post("/{task_id}/subtasks", response_model=TaskOut, status_code=201)
async def add_subtask(task_id: uuid.UUID, data: TaskCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    parent = await task_service.get_task_or_404(db, user, task_id)
    sub_data = data.model_copy(update={"parent_id": parent.id})
    sub = await task_service.create_task(db, user, sub_data)
    return await task_service.serialize_task(db, user.id, sub)


@router.post("/{task_id}/attachments", response_model=AttachmentOut, status_code=201)
async def upload_task_attachment(
    task_id: uuid.UUID, file: UploadFile = File(...), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    task = await task_service.get_task_or_404(db, user, task_id)
    att = await attachment_service.save_upload(db, user, file, kind="task", task_id=task.id)
    await task_service.log_activity(db, user.id, task.id, task.title, "attachment_added", f"Attachment added: {att.filename}")
    # save_upload has already committed the file; this saves the history entry.
    await db.commit()
    return att


@router.get("/{task_id}/attachments", response_model=list[AttachmentOut])
async def list_task_attachments(task_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task_or_404(db, user, task_id)
    return await attachment_service.list_for_task(db, user, task.id)
