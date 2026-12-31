"""User preferences, data export and import (/settings), and notifications (/notifications).

Notifications are created by the reminder scheduler (``app.workers.scheduler``); the app only reads
them and marks them as read here.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.db import get_db
from app.core.errors import BadRequestError
from app.models.user import User
from app.schemas.settings import ImportIn, ImportOut, NotificationListOut, NotificationOut, PreferencesOut, PreferencesUpdate
from app.services import export_import, notifications
from app.services.auth import get_preferences

router = APIRouter(prefix="/settings", tags=["settings"])


# The preferences row is created with defaults if the user does not have one yet.
@router.get("/preferences", response_model=PreferencesOut)
async def get_prefs(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    pref = await get_preferences(db, user.id)
    return PreferencesOut.model_validate(pref)


# Changes only the fields that were sent. Null values are ignored.
@router.patch("/preferences", response_model=PreferencesOut)
async def update_prefs(data: PreferencesUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    pref = await get_preferences(db, user.id)
    fields = data.model_fields_set
    for name in ("focus_categories", "weights", "reminder_lead_minutes", "daily_summary_enabled", "daily_summary_time",
                 "weekly_summary_enabled", "weekly_summary_day", "weekly_summary_time", "browser_notifications",
                 "work_start", "work_end", "workdays"):
        if name in fields and getattr(data, name) is not None:
            setattr(pref, name, getattr(data, name))
    # Replace the raw weights with a clean copy: known keys only, each between 0 and 3. A bad value becomes
    # the neutral 1.0.
    if "weights" in fields and data.weights is not None:
        clean = {}
        for k in ("deadline", "impact", "urgency"):
            try:
                clean[k] = max(0.0, min(3.0, float(data.weights.get(k, 1.0))))
            except Exception:  # noqa: BLE001
                clean[k] = 1.0
        pref.weights = clean
    await db.commit()
    await db.refresh(pref)
    return PreferencesOut.model_validate(pref)


# Everything the user has, as JSON that /settings/import can read back.
@router.get("/export")
async def export_data(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await export_import.export_user_data(db, user)


# mode "merge" adds to the current data. mode "replace" deletes the current data first.
@router.post("/import", response_model=ImportOut)
async def import_data(data: ImportIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await export_import.import_user_data(db, user, data.data, mode=data.mode)


notifications_router = APIRouter(prefix="/notifications", tags=["notifications"])


@notifications_router.get("", response_model=NotificationListOut)
async def list_notifications(
    unread_only: bool = False, limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    items, unread = await notifications.list_notifications(db, user.id, unread_only=unread_only, limit=limit)
    return NotificationListOut(items=[NotificationOut.model_validate(n) for n in items], unread_count=unread)


# mark_read returns false for an unknown id and for another user's notification.
@notifications_router.post("/{notification_id}/read")
async def read_notification(notification_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    ok = await notifications.mark_read(db, user.id, notification_id)
    if not ok:
        raise BadRequestError("Notification not found.", code="not_found")
    return {"ok": True}


@notifications_router.post("/read-all")
async def read_all(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    updated = await notifications.mark_all_read(db, user.id)
    return {"updated": updated}
