"""Store each user's preferred application documents.

One row per user and kind (resume or cover letter). New job applications get a copy of that file.
"""
from alembic import op
import sqlalchemy as sa

revision = "d0a782be13ac"
down_revision = "b7c1f0a92d4e"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "job_document_defaults",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String(24), primary_key=True),
        # CASCADE: deleting the file also removes it as the default.
        sa.Column("attachment_id", sa.Uuid(), sa.ForeignKey("attachments.id", ondelete="CASCADE"), nullable=False),
    )


def downgrade():
    op.drop_table("job_document_defaults")
