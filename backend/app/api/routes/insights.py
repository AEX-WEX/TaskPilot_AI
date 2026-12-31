"""Dashboard and analytics. Read-only routes that return data built by the services."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.db import get_db
from app.models.user import User
from app.services import analytics, dashboard

router = APIRouter(tags=["insights"])


@router.get("/dashboard")
async def get_dashboard(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await dashboard.dashboard_overview(db, user)


@router.get("/analytics")
async def get_analytics(days: int = Query(30, ge=7, le=180), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await analytics.analytics_overview(db, user, days=days)


# Written summary of a day, week or month. With ai=false, or when no model answers, it is built from the
# numbers alone.
@router.get("/analytics/summary")
async def get_summary(
    period: str = Query("week", pattern="^(day|week|month)$"), ai: bool = True,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return await analytics.ai_summary(db, user, period=period, use_ai=ai)
