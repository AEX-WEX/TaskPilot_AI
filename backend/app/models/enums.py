from __future__ import annotations

TASK_STATUSES = ("active", "completed", "archived")
TASK_VIEWS = ("inbox", "today", "upcoming", "high_priority", "all", "finished", "archived")
TASK_SORTS = ("manual", "due", "priority", "created", "title", "completed")

PRIORITY_LABELS = {0: "Critical", 1: "High", 2: "Medium", 3: "Low"}
PRIORITY_CODES = {0: "P0", 1: "P1", 2: "P2", 3: "P3"}

SOURCE_VALUES = ("user", "ai", "rule", "default", "system")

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
AI_MODES = ("local_only", "cloud_preferred", "local_preferred")
AI_MODE_LABELS = {
    "local_only": "Local only",
    "cloud_preferred": "Cloud preferred, local fallback",
    "local_preferred": "Local preferred, optional cloud fallback",
}

INTENTS = ("ingest", "query", "plan", "email", "chat")

RECURRENCE_FREQS = ("daily", "weekdays", "weekly", "monthly", "yearly")

REMINDER_KINDS = ("deadline", "overdue", "interview", "followup", "daily_summary", "weekly_summary", "custom")
