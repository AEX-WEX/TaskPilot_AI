"""Request and response shapes for preferences, notifications, and data export and import."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 24-hour HH:MM.
_TIME_RE = r"^([01]\d|2[0-3]):[0-5]\d$"


class PreferencesOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    focus_categories: list[str] = Field(default_factory=list)
    weights: dict[str, float] = Field(default_factory=lambda: {"deadline": 1.0, "impact": 1.0, "urgency": 1.0})
    reminder_lead_minutes: int = 60
    daily_summary_enabled: bool = True
    daily_summary_time: str = "08:30"
    weekly_summary_enabled: bool = True
    weekly_summary_day: int = 0
    weekly_summary_time: str = "18:00"
    browser_notifications: bool = True
    work_start: str = "09:00"
    work_end: str = "18:00"
    workdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])


# Only the fields that were sent are changed.
class PreferencesUpdate(BaseModel):
    focus_categories: list[str] | None = None
    weights: dict[str, float] | None = None
    reminder_lead_minutes: int | None = Field(default=None, ge=0, le=10080)
    daily_summary_enabled: bool | None = None
    daily_summary_time: str | None = None
    weekly_summary_enabled: bool | None = None
    weekly_summary_day: int | None = Field(default=None, ge=0, le=6)
    weekly_summary_time: str | None = None
    browser_notifications: bool | None = None
    work_start: str | None = None
    work_end: str | None = None
    workdays: list[int] | None = None

    @field_validator("daily_summary_time", "weekly_summary_time", "work_start", "work_end")
    @classmethod
    def check_time(cls, v: str | None) -> str | None:
        if v is None:
            return v
        import re

        if not re.match(_TIME_RE, v):
            raise ValueError("Time must be HH:MM (24h)")
        return v

    @field_validator("workdays")
    @classmethod
    def check_workdays(cls, v: list[int] | None) -> list[int] | None:
        """Remove duplicates and values that are not a weekday (0 = Monday to 6)."""
        if v is None:
            return v
        return sorted({int(d) for d in v if 0 <= int(d) <= 6})


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    title: str
    body: str
    link: str | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    read_at: datetime | None = None
    created_at: datetime


class NotificationListOut(BaseModel):
    items: list[NotificationOut]
    unread_count: int


# data is the content of an export file. Any JSON object is accepted here; the import service checks it.
class ImportIn(BaseModel):
    data: dict[str, Any]
    mode: str = "merge"  # merge | replace


class ImportOut(BaseModel):
    imported: dict[str, int]
    mode: str
    warnings: list[str] = Field(default_factory=list)


# Shape of a written summary, for reference. The analytics route returns a plain dict.
class SummaryOut(BaseModel):
    period: str
    title: str
    summary: str
    provider: str
    used_ai: bool = False
    stats: dict[str, Any] = Field(default_factory=dict)
    generated_at: datetime
