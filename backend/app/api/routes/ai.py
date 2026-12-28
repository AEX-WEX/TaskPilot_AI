from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.db import get_db
from app.models.user import User
from app.schemas.ai import (
    AISettingsOut,
    AISettingsUpdate,
    AIUsageSummaryOut,
    ProviderConfigOut,
    ProviderTestIn,
    ProviderTestOut,
    ProviderUpdate,
)
from app.services import ai_config

router = APIRouter(prefix="/ai", tags=["ai"])


@router.get("/settings", response_model=AISettingsOut)
async def get_settings(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_config.ai_settings_out(db, user)


@router.patch("/settings", response_model=AISettingsOut)
async def update_settings(data: AISettingsUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_config.update_ai_settings(db, user, data)


@router.get("/providers", response_model=list[ProviderConfigOut])
async def list_providers(refresh: bool = False, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_config.provider_overview(db, user, refresh=refresh)


@router.put("/providers/{provider}", response_model=ProviderConfigOut)
async def put_provider(provider: str, data: ProviderUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_config.upsert_provider(db, user, provider, data)


@router.delete("/providers/{provider}", response_model=ProviderConfigOut)
async def delete_provider(provider: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_config.reset_provider(db, user, provider)


@router.post("/providers/{provider}/test", response_model=ProviderTestOut)
async def test_provider(provider: str, data: ProviderTestIn | None = None, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_config.test_provider(db, user, provider, data)


@router.get("/providers/{provider}/models")
async def provider_models(
    provider: str, base_url: str | None = None, api_key: str | None = None,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    models = await ai_config.list_models(db, user, provider, base_url=base_url, api_key=api_key)
    return {"provider": provider, "models": models}


@router.get("/usage", response_model=AIUsageSummaryOut)
async def usage(days: int = Query(30, ge=1, le=365), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_config.usage_summary(db, user, days=days)
