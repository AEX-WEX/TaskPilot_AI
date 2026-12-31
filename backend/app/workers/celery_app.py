"""Celery application for background jobs (embeddings and maintenance).

Optional: TaskPilot works without a Celery worker; these tasks are best-effort enhancements.
Start with:  celery -A app.workers.celery_app.celery_app worker --loglevel=info --pool=solo
(--pool=solo is needed on Windows.) The tasks are in app/workers/tasks.py. Reminders do not use Celery,
see scheduler.py.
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
    # A task is only removed from the queue when it is finished, so it is not lost when the worker stops. The
    # tasks here are safe to run twice.
    task_acks_late=True,
    # Take one task at a time, so a slow one does not hold others back.
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    # Seconds. The soft limit raises an error inside the task first; the hard limit kills it.
    task_time_limit=300,
    task_soft_time_limit=240,
    # Seconds between runs. These only run when a Celery beat process is started as well.
    beat_schedule={
        "reindex-stale-embeddings": {"task": "taskpilot.reindex_embeddings", "schedule": 900.0},
        "repair-recurrences": {"task": "taskpilot.repair_recurrences", "schedule": 300.0},
        "cleanup-old-usage": {"task": "taskpilot.cleanup_usage", "schedule": 86400.0},
    },
)
