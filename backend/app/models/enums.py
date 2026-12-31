"""Allowed values and labels, stored as plain strings or numbers instead of database enums.

Adding a value therefore needs no migration. Some tuples here only document the allowed values.
"""
from __future__ import annotations

TASK_STATUSES = ("active", "completed", "archived")
TASK_VIEWS = ("inbox", "today", "upcoming", "high_priority", "all", "finished", "archived")
TASK_SORTS = ("manual", "due", "priority", "created", "title", "completed")

# Lower number means more important.
PRIORITY_LABELS = {0: "Critical", 1: "High", 2: "Medium", 3: "Low"}
PRIORITY_CODES = {0: "P0", 1: "P1", 2: "P2", 3: "P3"}

# Who set a value such as a task's category or priority.
SOURCE_VALUES = ("user", "ai", "rule", "default", "system")

# In the usual order of an application.
JOB_STAGES = [
    "to_apply",
    "applied",
    "follow_up_required",
    "interview_scheduled",
    "interview_completed",
    "offer_received",
    "rejected",
    "withdrawn",
]
JOB_STAGE_LABELS = {
    "to_apply": "To Apply",
    "applied": "Applied",
    "follow_up_required": "Follow-up Required",
    "interview_scheduled": "Interview Scheduled",
    "interview_completed": "Interview Completed",
    "offer_received": "Offer Received",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
# Stages that still need attention. Job reminders are only delivered for these.
JOB_ACTIVE_STAGES = ["to_apply", "applied", "follow_up_required", "interview_scheduled", "interview_completed"]
JOB_PENDING_STAGES = ["to_apply", "applied", "follow_up_required", "interview_scheduled"]

EMAIL_DRAFT_STATUSES = ("draft", "sent", "discarded")

PROVIDER_NAMES = ("ollama", "openai", "gemini", "anthropic", "groq", "openrouter", "nvidia", "custom")
CLOUD_PROVIDERS = ("openai", "gemini", "anthropic", "groq", "openrouter", "nvidia", "custom")
PROVIDER_LABELS = {
    "ollama": "Ollama (local)",
    "openai": "OpenAI",
    "gemini": "Google Gemini",
    "anthropic": "Anthropic",
    "groq": "Groq",
    "openrouter": "OpenRouter",
    "nvidia": "NVIDIA",
    "custom": "Custom OpenAI-compatible",
}
# local_only never calls a cloud model. The other modes also need the user's cloud consent.
AI_MODES = ("local_only", "cloud_preferred", "local_preferred")
AI_MODE_LABELS = {
    "local_only": "Local only",
    "cloud_preferred": "Cloud preferred, local fallback",
    "local_preferred": "Local preferred, optional cloud fallback",
}

# What the assistant thinks a chat message is asking for.
INTENTS = ("ingest", "query", "plan", "email", "chat")

RECURRENCE_FREQS = ("daily", "weekdays", "weekly", "monthly", "yearly")

REMINDER_KINDS = ("deadline", "overdue", "interview", "followup", "daily_summary", "weekly_summary", "custom")
