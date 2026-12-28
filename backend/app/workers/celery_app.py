"""Celery application for background jobs (embeddings, maintenance, summaries).

Optional: TaskPilot works without a Celery worker; these tasks are best-effort enhancements.
Start with:  celery -A app.workers.celery_app.celery_app worker --loglevel=info --pool=solo   (Windows)
"""
from __future__ import annotations

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "taskpilot",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    task_time_limit=300,
    task_soft_time_limit=240,
    beat_schedule={
        "reindex-stale-embeddings": {"task": "taskpilot.reindex_embeddings", "schedule": 900.0},
        "repair-recurrences": {"task": "taskpilot.repair_recurrences", "schedule": 300.0},
        "cleanup-old-usage": {"task": "taskpilot.cleanup_usage", "schedule": 86400.0},
    },
)
