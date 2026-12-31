"""Trash (/trash): list, restore and permanently delete tasks and job applications.

Normal deletes only set ``deleted_at``. The scheduler removes items for good after the retention
time (``trash_retention_days``).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.db import get_db
from app.models.user import User
from app.services import trash as trash_service

router = APIRouter(prefix="/trash", tags=["trash"])


# One row in the trash. expires_at is when it will be deleted for good.
class TrashItemOut(BaseModel):
    kind: Literal["task", "job"]
    id: uuid.UUID
    title: str
    subtitle: str | None = None
    deleted_at: datetime
    expires_at: datetime


class TrashOut(BaseModel):
    items: list[TrashItemOut]
    total: int
    retention_days: int


# Tasks and job applications are separate lists, because their ids come from different tables.
class TrashIdsIn(BaseModel):
    task_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)
    job_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)


@router.get("", response_model=TrashOut)
async def list_trash(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await trash_service.list_trash(db, user)


# Brings items back, with their subtasks and reminders.
@router.post("/restore")
async def restore(data: TrashIdsIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"restored": await trash_service.restore(db, user, data.task_ids, data.job_ids)}


# Deletes the chosen items and their files for good. Only items already in the trash are affected.
@router.post("/purge")
async def purge(data: TrashIdsIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"deleted": await trash_service.purge(db, user, data.task_ids, data.job_ids)}


@router.delete("")
async def empty_trash(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # None means "everything of this kind", unlike an empty list, which means nothing.
    return {"deleted": await trash_service.purge(db, user, None, None)}
