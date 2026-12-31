"""Collects every route module under the /api/v1 prefix.

``app.main`` mounts ``api_router``. A module can export more than one router when its paths have
different prefixes (for example jobs, emails and Gmail).
"""
from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import ai, assistant, auth, categories, health, insights, jobs, settings, tasks, trash

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(tasks.router)
api_router.include_router(trash.router)
api_router.include_router(categories.router)
api_router.include_router(categories.tags_router)
api_router.include_router(assistant.router)
api_router.include_router(ai.router)
api_router.include_router(settings.router)
api_router.include_router(settings.notifications_router)
api_router.include_router(insights.router)
api_router.include_router(jobs.router)
api_router.include_router(jobs.emails_router)
api_router.include_router(jobs.gmail_router)
