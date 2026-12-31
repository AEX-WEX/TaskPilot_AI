"""Health and version endpoints. They are public, so they must not return secrets.

/ready is polled by scripts/start.ps1. The Docker health check uses the separate /health in
``app.main``.
"""
from __future__ import annotations

import platform
import time

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_user
from app.core.config import settings
from app.core.db import get_db
from app.graphs.checkpointer import checkpointer_kind
from app.llm_providers.registry import LOCAL_RECOMMENDATIONS
from app.models.user import User

router = APIRouter(tags=["system"])
# Used for the uptime in /ready.
_STARTED = time.time()


@router.get("/health")
async def health():
    return {"status": "ok", "app": settings.app_name, "version": settings.app_version, "environment": settings.app_env}


# Checks that the database answers. The HTTP status is always 200; read "status" to see problems.
# "checkpointer" tells whether assistant state is stored in Postgres or only in memory.
@router.get("/ready")
async def ready(db: AsyncSession = Depends(get_db)):
    checks: dict[str, dict] = {}
    ok = True
    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = {"ok": True, "kind": db.bind.dialect.name if db.bind is not None else "unknown"}
    except Exception as exc:  # noqa: BLE001
        ok = False
        checks["database"] = {"ok": False, "detail": str(exc)[:200]}
    checks["checkpointer"] = {"ok": True, "kind": checkpointer_kind()}
    return {"status": "ready" if ok else "degraded", "checks": checks, "uptime_seconds": round(time.time() - _STARTED, 1)}


# Version and environment details. Works with or without a session.
@router.get("/system/info")
async def system_info(user: User | None = Depends(get_optional_user)):
    return {
        "app": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env,
        "python": platform.python_version(),
        "platform": platform.system(),
        "checkpointer": checkpointer_kind(),
        "embeddings_backend": settings.embeddings_backend,
        "ai_modes": ["local_only", "cloud_preferred", "local_preferred"],
        "recommended_local_models": LOCAL_RECOMMENDATIONS,
        "authenticated": user is not None,
    }
