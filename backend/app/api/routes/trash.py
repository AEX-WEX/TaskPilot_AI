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


class TrashIdsIn(BaseModel):
    task_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)
    job_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)


@router.get("", response_model=TrashOut)
async def list_trash(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await trash_service.list_trash(db, user)


@router.post("/restore")
async def restore(data: TrashIdsIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"restored": await trash_service.restore(db, user, data.task_ids, data.job_ids)}


@router.post("/purge")
async def purge(data: TrashIdsIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"deleted": await trash_service.purge(db, user, data.task_ids, data.job_ids)}


@router.delete("")
async def empty_trash(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"deleted": await trash_service.purge(db, user, None, None)}
