"""add streak_state to tasks

Revision ID: e3f5b9c4a120
Revises: d0a782be13ac
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e3f5b9c4a120"
down_revision = "d0a782be13ac"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tasks",
        sa.Column("streak_state", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("tasks", "streak_state")
