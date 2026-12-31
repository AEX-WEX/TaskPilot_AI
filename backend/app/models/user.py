"""User accounts and their settings: preferences, AI settings and model providers."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType, TimestampMixin, UUIDPk, utcnow


# timezone decides what "today" means for due dates, reminders and streaks.
class User(Base, UUIDPk, TimestampMixin):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)


# One row per user. Times are "HH:MM" in the user's timezone.
class UserPreference(Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    focus_categories: Mapped[list] = mapped_column(JSONType, default=lambda: ["job-applications", "interviews", "professional-work"])
    # Multipliers for the rule engine. 1.0 is neutral.
    weights: Mapped[dict] = mapped_column(JSONType, default=lambda: {"deadline": 1.0, "impact": 1.0, "urgency": 1.0})
    reminder_lead_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    daily_summary_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    daily_summary_time: Mapped[str] = mapped_column(String(5), default="08:30", nullable=False)
    weekly_summary_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    weekly_summary_day: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 0 = Monday
    weekly_summary_time: Mapped[str] = mapped_column(String(5), default="18:00", nullable=False)
    browser_notifications: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    work_start: Mapped[str] = mapped_column(String(5), default="09:00", nullable=False)
    work_end: Mapped[str] = mapped_column(String(5), default="18:00", nullable=False)
    # 0 = Monday.
    workdays: Mapped[list] = mapped_column(JSONType, default=lambda: [0, 1, 2, 3, 4])
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# How the AI is used. The defaults keep everything on the local model.
class AISetting(Base):
    __tablename__ = "ai_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    mode: Mapped[str] = mapped_column(String(24), default="local_only", nullable=False)
    local_model: Mapped[str] = mapped_column(String(160), default="qwen3:4b", nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.2, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=45, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=1200, nullable=False)
    fallback_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Cloud models are never called while this is false, whatever the mode is.
    cloud_consent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Order in which cloud providers are tried.
    provider_order: Mapped[list] = mapped_column(JSONType, default=list)
    embedding_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# The user's own settings for one provider. Empty fields fall back to AISetting or the provider's defaults.
class ProviderConfig(Base, UUIDPk, TimestampMixin):
    __tablename__ = "provider_configs"
    __table_args__ = (UniqueConstraint("user_id", "provider", name="uq_provider_configs_user_provider"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    api_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    temperature: Mapped[float | None] = mapped_column(Float, nullable=True)
    timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
