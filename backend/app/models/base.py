"""Shared building blocks for the database models: base class, id, timestamps, trash and vectors.

The app runs on PostgreSQL; the unit tests run on SQLite. The column types here work on both.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

# JSONB on PostgreSQL, plain JSON elsewhere.
JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# Random UUID primary key, created in Python so the id is known before the row is saved.
class UUIDPk:
    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)


# created_at and updated_at in UTC. updated_at changes on every ORM update.
class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now(), nullable=False
    )


class TrashMixin:
    """Soft delete. Rows with ``deleted_at`` set are hidden from ORM queries (see app.core.db)."""

    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class Vector384(TypeDecorator):
    """pgvector column on PostgreSQL, JSON list fallback on SQLite (used by unit tests)."""

    impl = JSON
    # Tells SQLAlchemy that queries with this type can be cached.
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            # Imported here so that SQLite runs do not need pgvector.
            from pgvector.sqlalchemy import Vector

            return dialect.type_descriptor(Vector(384))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value, dialect):
        """Convert to plain floats before saving: embedding models may return other number types."""
        if value is None:
            return None
        return [float(x) for x in value]

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return [float(x) for x in value]
