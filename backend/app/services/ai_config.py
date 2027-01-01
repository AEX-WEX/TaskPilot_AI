"""AI configuration service: provider settings, health, discovery, testing and usage.

Used by the /ai routes (the AI settings page). It stores the user's choices in AISetting (one row per
user) and ProviderConfig (one row per provider). The LLM router reads those rows to decide which model
to call. API keys are stored encrypted and only a masked form is ever returned.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret, encrypt_secret, mask_secret
from app.core.errors import BadRequestError, NotFoundError
from app.core.timeutil import utcnow
from app.llm_providers.base import LLMMessage, ProviderError, RuntimeConfig
from app.llm_providers.providers import ChatModelProvider, model_available
from app.llm_providers.registry import PROVIDER_INFO
from app.llm_providers.router import router
from app.core.config import settings
from app.models.ai import AIUsageLog, AssistantMessage
from app.models.user import AISetting, ProviderConfig, User
from app.schemas.ai import AISettingsUpdate, ProviderTestIn, ProviderUpdate
from app.services.auth import get_ai_settings

# Sent to the UI as `requires_api_key`. 'custom' is not here because a self-hosted endpoint may need no key.
CLOUD_NEEDS_KEY = {"openai", "gemini", "anthropic", "groq", "openrouter", "nvidia"}


def _validate_provider(provider: str) -> str:
    if provider not in PROVIDER_INFO:
        raise NotFoundError(f"Unknown provider '{provider}'.")
    return provider


def _runtime_for_test(provider: str, base_cfg: RuntimeConfig, overrides: ProviderTestIn | None) -> RuntimeConfig:
    """Copy the saved config and apply values typed in the form, so a test never changes the saved one."""
    cfg = RuntimeConfig(**base_cfg.__dict__)
    if overrides:
        if overrides.api_key:
            cfg.api_key = overrides.api_key
        if overrides.base_url:
            cfg.base_url = overrides.base_url
        if overrides.model:
            cfg.model = overrides.model
    return cfg


async def ai_settings_out(db: AsyncSession, user: User) -> dict:
    """The user's global AI settings, plus the model that would be tried first right now."""
    ai = await get_ai_settings(db, user.id)
    chain = await router.resolve_chain(db, user.id)
    return {
        "mode": ai.mode,
        "active_model": chain[0].model if chain else None,
        "local_model": ai.local_model,
        "temperature": ai.temperature,
        "timeout_seconds": ai.timeout_seconds,
        "max_tokens": ai.max_tokens,
        "fallback_enabled": ai.fallback_enabled,
        "cloud_consent": ai.cloud_consent,
        "provider_order": list(ai.provider_order or []),
        "embedding_enabled": ai.embedding_enabled,
    }


async def update_ai_settings(db: AsyncSession, user: User, data: AISettingsUpdate) -> dict:
    """Save only the fields the client sent. Commits and clears the user's cached provider health."""
    ai = await get_ai_settings(db, user.id)
    fields = data.model_fields_set
    if "mode" in fields and data.mode:
        ai.mode = data.mode
    if "local_model" in fields and data.local_model is not None:
        model = data.local_model.strip()
        if not model:
            raise BadRequestError("A local model name is required.")
        ai.local_model = model
        # The local model is stored in two places. The router prefers the provider row over the setting, so both
        # must change together.
        row = await _get_row(db, user.id, "ollama")
        if row is None:
            row = ProviderConfig(user_id=user.id, provider="ollama", enabled=True, model=model)
            db.add(row)
        else:
            row.model = model
    if "temperature" in fields and data.temperature is not None:
        ai.temperature = float(data.temperature)
    if "timeout_seconds" in fields and data.timeout_seconds is not None:
        ai.timeout_seconds = int(data.timeout_seconds)
    if "max_tokens" in fields and data.max_tokens is not None:
        ai.max_tokens = int(data.max_tokens)
    if "fallback_enabled" in fields and data.fallback_enabled is not None:
        ai.fallback_enabled = bool(data.fallback_enabled)
    if "cloud_consent" in fields and data.cloud_consent is not None:
        ai.cloud_consent = bool(data.cloud_consent)
        if not ai.cloud_consent and ai.mode != "local_only":
            # Removing consent means local-only behaviour until the user opts back in.
            # Nothing to change here: the router's resolve_chain() skips cloud providers when consent is off.
            pass
    if "provider_order" in fields and data.provider_order is not None:
        # Cloud providers only (Ollama is always the local fallback), de-duplicated, order preserved.
        seen: list[str] = []
        for p in data.provider_order:
            if p in PROVIDER_INFO and p != "ollama" and p not in seen:
                seen.append(p)
        ai.provider_order = seen
    if "embedding_enabled" in fields and data.embedding_enabled is not None:
        ai.embedding_enabled = bool(data.embedding_enabled)
    await db.commit()
    router.invalidate_health(user.id)
    return await ai_settings_out(db, user)


async def _get_row(db: AsyncSession, user_id: uuid.UUID, provider: str) -> ProviderConfig | None:
    return (
        await db.execute(select(ProviderConfig).where(ProviderConfig.user_id == user_id, ProviderConfig.provider == provider))
    ).scalar_one_or_none()


def _configured(provider: str, cfg: RuntimeConfig, row: ProviderConfig | None) -> bool:
    """True when the provider has enough settings to be worth a health check."""
    if provider == "ollama":
        return bool(row is not None or cfg.enabled)
    if not cfg.enabled:
        return False
    if provider == "custom":
        return bool(cfg.base_url)
    return bool(cfg.api_key)


async def check_health(provider: str, cfg: RuntimeConfig, *, use_cache: bool = True, user_id: uuid.UUID | None = None, cache_ttl: float = 20.0) -> dict[str, Any]:
    """Ask a provider if it is reachable and return the result as a dict.

    This is a network call, so results are cached for `cache_ttl` seconds when `user_id` is given.
    """
    # The key starts with the user id because router.invalidate_health() clears entries by that prefix.
    cache_key = f"{user_id}:{provider}" if user_id else None
    if use_cache and cache_key:
        cached = router.cached_health(cache_key, ttl=cache_ttl)
        if cached is not None:
            return cached
    health = await ChatModelProvider(cfg).health()
    result = {
        "ok": health.ok,
        "status": health.status,
        "detail": health.detail,
        "latency_ms": health.latency_ms,
        "checked_at": utcnow().isoformat(),
        "model_count": len(health.models),
    }
    if cache_key:
        router.set_cached_health(cache_key, result)
    return result


async def provider_overview(db: AsyncSession, user: User, *, refresh: bool = False) -> list[dict]:
    """One entry per known provider for the settings page: saved values, health and circuit state.

    Providers that are not set up are reported as "unconfigured" without a network call. `refresh` skips the
    health cache.
    """
    ai, rows, configs = await router.load_configs(db, user.id)
    chain = await router.resolve_chain(db, user.id)
    chain_names = {c.provider for c in chain}
    out: list[dict] = []
    for name, info in PROVIDER_INFO.items():
        row = rows.get(name)
        cfg = configs[name]
        configured = _configured(name, cfg, row)
        if name == "ollama" or configured:
            health = await check_health(name, cfg, use_cache=not refresh, user_id=user.id)
        else:
            health = {
                "ok": False, "status": "unconfigured",
                "detail": (
                    "Add a base URL and model to use this endpoint." if name == "custom"
                    else "Add an API key to enable this provider."
                ),
                "latency_ms": None, "checked_at": utcnow().isoformat(),
            }
        out.append(
            {
                "provider": name,
                "label": info["label"],
                "is_local": bool(info["is_local"]),
                "enabled": cfg.enabled,
                "configured": configured,
                "model": cfg.model or None,
                "base_url": cfg.base_url or None,
                "has_api_key": bool(cfg.api_key),
                "api_key_masked": mask_secret(cfg.api_key) if cfg.api_key else None,
                "temperature": row.temperature if row else None,
                "timeout_seconds": row.timeout_seconds if row else None,
                "max_tokens": row.max_tokens if row else None,
                "requires_api_key": name in CLOUD_NEEDS_KEY,
                "default_base_url": info["default_base_url"] or None,
                "suggested_model": info["suggested_model"] or None,
                "health": health,
                "circuit": router.breakers.snapshot(f"{user.id}:{name}"),
                "in_active_chain": name in chain_names,
                "help": info["help"],
            }
        )
    return out


async def upsert_provider(db: AsyncSession, user: User, provider: str, data: ProviderUpdate) -> dict:
    """Create or update one provider's settings and return its fresh overview entry.

    Commits. The API key is encrypted before saving; an empty key means "keep the current one", and
    `clear_api_key` removes it.
    """
    _validate_provider(provider)
    row = await _get_row(db, user.id, provider)
    if row is None:
        # Cloud providers start disabled, so saving a key alone does not turn one on.
        row = ProviderConfig(user_id=user.id, provider=provider, enabled=provider == "ollama")
        db.add(row)
    fields = data.model_fields_set
    if "enabled" in fields and data.enabled is not None:
        row.enabled = data.enabled
    if "model" in fields:
        row.model = (data.model or "").strip() or None
    if "base_url" in fields:
        base = (data.base_url or "").strip().rstrip("/")
        if base and not (base.startswith("http://") or base.startswith("https://")):
            raise BadRequestError("Base URL must start with http:// or https://")
        row.base_url = base or None
    if data.clear_api_key:
        row.api_key_encrypted = None
    elif data.api_key is not None and data.api_key.strip():
        row.api_key_encrypted = encrypt_secret(data.api_key.strip())
    if "temperature" in fields:
        row.temperature = data.temperature
    if "timeout_seconds" in fields:
        row.timeout_seconds = data.timeout_seconds
    if "max_tokens" in fields:
        row.max_tokens = data.max_tokens
    # Keep the global setting in step with the provider row (see update_ai_settings).
    if provider == "ollama" and "model" in fields and row.model:
        ai = await get_ai_settings(db, user.id)
        ai.local_model = row.model
    await db.commit()
    # Old health and failure counts belong to the old settings, so start clean.
    router.invalidate_health(user.id)
    router.breakers.reset(f"{user.id}:{provider}")
    overview = await provider_overview(db, user, refresh=True)
    return next(p for p in overview if p["provider"] == provider)


async def reset_provider(db: AsyncSession, user: User, provider: str) -> dict:
    """Delete the saved settings (including the key) so the provider goes back to defaults. Commits."""
    _validate_provider(provider)
    row = await _get_row(db, user.id, provider)
    if row is not None:
        await db.delete(row)
        await db.commit()
    router.invalidate_health(user.id)
    router.breakers.reset(f"{user.id}:{provider}")
    overview = await provider_overview(db, user, refresh=True)
    return next(p for p in overview if p["provider"] == provider)


async def test_provider(db: AsyncSession, user: User, provider: str, overrides: ProviderTestIn | None = None) -> dict:
    """Check a provider with the saved settings or with unsaved form values.

    A normal test only checks that the endpoint answers. With `overrides.deep` it also sends one tiny prompt,
    which proves the model can really reply.
    """
    _validate_provider(provider)
    _, _, configs = await router.load_configs(db, user.id)
    cfg = _runtime_for_test(provider, configs[provider], overrides)
    started = time.perf_counter()
    deep_ok = None
    deep_detail = ""
    if provider == "ollama" or (provider == "custom" and cfg.base_url) or cfg.api_key:
        health = await ChatModelProvider(cfg).health()
        ok, status, detail, models = health.ok, health.status, health.detail, health.models
        if overrides and overrides.deep and ok:
            try:
                # Call the provider directly, not through the router, so no fallback can hide a failure.
                res = await ChatModelProvider(cfg).complete(
                    [LLMMessage(role="user", content="Reply with the single word OK.")], temperature=0, max_tokens=8, timeout=min(25.0, float(cfg.timeout_seconds))
                )
                deep_ok = True
                deep_detail = f"Model replied in {res.latency_ms} ms."
            except ProviderError as exc:
                deep_ok = False
                deep_detail = f"Model call failed ({exc.kind}): {exc.message}"
                ok, status = False, "unavailable" if exc.kind != "auth" else "auth_error"
                detail = deep_detail
    # No key: health() still returns a clear message, but a deep test would be pointless.
    else:
        health = await ChatModelProvider(cfg).health()
        ok, status, detail, models = health.ok, health.status, health.detail, health.models
    latency = int((time.perf_counter() - started) * 1000)
    result = {
        "provider": provider,
        "ok": bool(ok),
        "status": status,
        "detail": detail,
        "latency_ms": latency,
        "models": models[:200],
        "checked_at": utcnow().isoformat(),
        "deep_ok": deep_ok,
        "deep_detail": deep_detail or None,
    }
    # Cache as the provider's current health only when testing the saved configuration.
    if not overrides or not (overrides.api_key or overrides.base_url or overrides.model):
        router.set_cached_health(f"{user.id}:{provider}", {
            "ok": bool(ok), "status": status, "detail": detail, "latency_ms": latency,
            "checked_at": result["checked_at"], "model_count": len(models),
        })
    return result


async def list_models(db: AsyncSession, user: User, provider: str, *, base_url: str | None = None, api_key: str | None = None) -> list[str]:
    """Model names the provider offers. `base_url` and `api_key` let the form list models before saving."""
    _validate_provider(provider)
    _, _, configs = await router.load_configs(db, user.id)
    cfg = RuntimeConfig(**configs[provider].__dict__)
    if base_url:
        cfg.base_url = base_url
    if api_key:
        cfg.api_key = api_key
    health = await ChatModelProvider(cfg).health()
    return health.models


async def usage_summary(db: AsyncSession, user: User, *, days: int = 30, limit: int = 12) -> dict:
    """Totals of the user's AI calls for the last `days`, grouped by provider and by task type.

    `recent` holds the newest `limit` calls and is not limited to the time window.
    """
    since = utcnow() - timedelta(days=max(1, min(days, 365)))
    rows = (
        await db.execute(select(AIUsageLog).where(AIUsageLog.user_id == user.id, AIUsageLog.created_at >= since))
    ).scalars().all()
    total = len(rows)
    ok = sum(1 for r in rows if r.success)
    fallback = sum(1 for r in rows if r.fallback_used and r.success)
    tokens = sum(r.total_tokens or 0 for r in rows)
    latencies = sorted(r.latency_ms for r in rows if r.success and r.latency_ms is not None)

    def percentile(percent: int) -> int | None:
        # Nearest rank, including the single-sample case.
        return latencies[(len(latencies) * percent - 1) // 100] if latencies else None
    by_provider: dict[str, dict] = {}
    by_task: dict[str, dict] = {}
    costs = {}
    decisions = await db.scalars(select(AssistantMessage.meta["approval_decision"]["approved"].as_boolean()).where(
        AssistantMessage.user_id == user.id, AssistantMessage.role == "assistant", AssistantMessage.created_at >= since))
    votes = [vote for vote in decisions if isinstance(vote, bool)]
    for r in rows:
        # `_lat` collects latencies for the average below and is removed before returning.
        p = by_provider.setdefault(r.provider, {"provider": r.provider, "calls": 0, "success": 0, "tokens": 0, "avg_latency_ms": 0.0, "_lat": []})
        p["calls"] += 1
        p["success"] += 1 if r.success else 0
        p["tokens"] += r.total_tokens or 0
        if r.success and r.latency_ms:
            p["_lat"].append(r.latency_ms)
        t = by_task.setdefault(r.task_type, {"task_type": r.task_type, "calls": 0, "success": 0, "tokens": 0})
        t["calls"] += 1
        t["success"] += 1 if r.success else 0
        t["tokens"] += r.total_tokens or 0
        if r.success:
            cost = costs.setdefault(r.task_type, {"workflow": r.task_type, "usd": 0.0, "unpriced": 0})
            estimate = settings.token_cost(r.provider, r.model, r.prompt_tokens, r.completion_tokens)
            if estimate is None:
                cost["unpriced"] += 1
            else:
                cost["usd"] += estimate["total"]
    for p in by_provider.values():
        lat = p.pop("_lat")
        p["avg_latency_ms"] = round(sum(lat) / len(lat), 1) if lat else 0.0
    recent_rows = (
        await db.execute(
            select(AIUsageLog).where(AIUsageLog.user_id == user.id).order_by(AIUsageLog.created_at.desc()).limit(limit)
        )
    ).scalars().all()
    recent = [
        {
            "id": str(r.id), "provider": r.provider, "model": r.model, "task_type": r.task_type,
            "success": r.success, "fallback_used": r.fallback_used, "total_tokens": r.total_tokens,
            "latency_ms": r.latency_ms, "error": r.error, "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in recent_rows
    ]
    _, _, configs = await router.load_configs(db, user.id)
    return {
        "workflow_costs": list(costs.values()),
        "approval_count": len(votes),
        "approval_rate": round(100 * sum(votes) / len(votes), 1) if votes else None,
        "p50_latency_ms": percentile(50),
        "p95_latency_ms": percentile(95),
        "tokens_per_success": round(sum(r.total_tokens or 0 for r in rows if r.success) / ok, 1) if ok else None,
        "total_calls": total,
        "successful_calls": ok,
        "failed_calls": total - ok,
        "fallback_calls": fallback,
        "total_tokens": tokens,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
        "by_provider": sorted(by_provider.values(), key=lambda x: -x["calls"]),
        "by_task": sorted(by_task.values(), key=lambda x: -x["calls"]),
        "recent": recent,
        "circuit_states": {name: router.breakers.snapshot(f"{user.id}:{name}") for name in configs},
    }
