"""All database tables in one import.

Importing this package registers every model on ``Base.metadata``. Alembic (migrations/env.py)
needs that to see the whole schema, so a new model file must be imported here.
"""
from app.models.ai import AIUsageLog, AssistantConversation, AssistantMessage
from app.models.base import Base
from app.models.job import EmailDraft, GmailCredential, JobApplication, JobApplicationEvent
from app.models.productivity import Notification, Reminder
from app.models.task import (
    Attachment,
    Category,
    Tag,
    Task,
    TaskActivity,
    TaskDependency,
    TaskEmbedding,
    task_tags,
)
from app.models.user import AISetting, ProviderConfig, User, UserPreference

__all__ = [
    "Base",
    "User",
    "UserPreference",
    "AISetting",
    "ProviderConfig",
    "Category",
    "Tag",
    "Task",
    "TaskDependency",
    "TaskActivity",
    "TaskEmbedding",
    "Attachment",
    "task_tags",
    "JobApplication",
    "JobApplicationEvent",
    "EmailDraft",
    "GmailCredential",
    "Reminder",
    "Notification",
    "AIUsageLog",
    "AssistantConversation",
    "AssistantMessage",
]
