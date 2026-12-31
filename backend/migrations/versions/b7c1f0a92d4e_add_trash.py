"""add trash (deleted_at) to tasks and job applications

Deleting an item now sets deleted_at instead of removing the row, so it can be restored. The index
is for the filter that hides these rows from every query.

Revision ID: b7c1f0a92d4e
Revises: 994be2f935c8
Create Date: 2026-12-30 17:20:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b7c1f0a92d4e'
down_revision: Union[str, None] = '994be2f935c8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for table in ("tasks", "job_applications"):
        op.add_column(table, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
        op.create_index(op.f(f"ix_{table}_deleted_at"), table, ["deleted_at"], unique=False)


def downgrade() -> None:
    # Trashed rows would reappear as normal ones without the column, so remove them.
    for table in ("job_applications", "tasks"):
        op.execute(f"DELETE FROM {table} WHERE deleted_at IS NOT NULL")
        op.drop_index(op.f(f"ix_{table}_deleted_at"), table_name=table)
        op.drop_column(table, "deleted_at")
