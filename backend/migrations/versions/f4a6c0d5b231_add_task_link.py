"""add link to tasks

The web address to act on, for example an application form. Existing tasks keep null.

Revision ID: f4a6c0d5b231
Revises: e3f5b9c4a120
"""
from alembic import op
import sqlalchemy as sa

revision = "f4a6c0d5b231"
down_revision = "e3f5b9c4a120"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("link", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("tasks", "link")
