"""Provider resolution, fallback chain, circuit breakers, retries and usage logging."""
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.core.logging import get_logger
from app.llm_providers.base import (
    LLMMessage,
    LLMResult,
    ProviderChainError,
    ProviderError,
    RuntimeConfig,
)
from app.llm_providers.providers import ChatModelProvider
from app.llm_providers.registry import PROVIDER_INFO
from app.models.ai import AIUsageLog
from app.models.user import AISetting, ProviderConfig, User
from app.services.auth import get_ai_settings

log = get_logger("llm.router")


@dataclass
class BreakerState:
    failures: int = 0
    opened_at: float | None = None
    last_error: str | None = None


class CircuitBreakers:
    def __init__(self, threshold: int | None = None, cooldown_seconds: int | None = None) -> None:
        self.threshold = threshold or settings.circuit_failure_threshold
        self.cooldown = cooldown_seconds or settings.circuit_cooldown_seconds
        self._states: dict[str, BreakerState] = {}

    def _state(self, key: str) -> BreakerState:
        return self._states.setdefault(key, BreakerState())

    def allow(self, key: str) -> bool:
        st = self._state(key)
        if st.opened_at is None:
            return True
        if time.monotonic() - st.opened_at >= self.cooldown:
            # Half-open: allow a probe request.
            st.opened_at = None
            return True
        return False

    def record_success(self, key: str) -> None:
        self._states[key] = BreakerState()

    def record_failure(self, key: str, error: str) -> None:
        st = self._state(key)
        st.failures += 1
        st.last_error = error[:400]
        if st.failures >= self.threshold:
            st.opened_at = time.monotonic()

    def snapshot(self, key: str) -> dict[str, Any]:
        st = self._states.get(key)
        if st is None:
            return {"state": "closed", "failures": 0, "last_error": None, "retry_in_seconds": 0}
        if st.opened_at is not None:
            remaining = max(0, int(self.cooldown - (time.monotonic() - st.opened_at)))
            return {
                "state": "open" if remaining > 0 else "half_open",
                "failures": st.failures,
                "last_error": st.last_error,
                "retry_in_seconds": remaining,
            }
        return {"state": "closed", "failures": st.failures, "last_error": st.last_error, "retry_in_seconds": 0}

    def reset(self, key: str) -> None:
        self._states.pop(key, None)


def _normalize_messages(messages: list[LLMMessage | dict]) -> list[LLMMessage]:
    out: list[LLMMessage] = []
    for m in messages:
        if isinstance(m, LLMMessage):
            out.append(m)
        elif isinstance(m, dict):
            out.append(LLMMessage(role=str(m.get("role", "user")), content=str(m.get("content", ""))))
        else:
            out.append(LLMMessage(role="user", content=str(m)))
    return out


class LLMRouter:
    def __init__(self) -> None:
        self.breakers = CircuitBreakers()
        self._health_cache: dict[str, tuple[float, Any]] = {}

    # ------------------------------------------------------------------ chain resolution
    @staticmethod
    def _config_from(provider: str, row: ProviderConfig | None, ai: AISetting) -> RuntimeConfig:
        info = PROVIDER_INFO[provider]
        api_key = decrypt_secret(row.api_key_encrypted) if row and row.api_key_encrypted else ""
        if provider == "ollama":
            model = (row.model if row and row.model else None) or ai.local_model or info["suggested_model"]
        else:
            model = (row.model if row and row.model else None) or info["suggested_model"] or ""
        base_url = (row.base_url if row and row.base_url else None) or info["default_base_url"]
        return RuntimeConfig(
            provider=provider,
            model=model,
            base_url=base_url,
            api_key=api_key,
            temperature=row.temperature if row and row.temperature is not None else ai.temperature,
            timeout_seconds=float(row.timeout_seconds if row and row.timeout_seconds else ai.timeout_seconds),
            max_tokens=int(row.max_tokens if row and row.max_tokens else ai.max_tokens),
            enabled=bool(row.enabled) if row is not None else provider == "ollama",
            is_local=bool(info["is_local"]),
            suggested_model=info["suggested_model"],
            config_id=row.id if row else None,
        )

    async def load_configs(self, db: AsyncSession, user_id) -> tuple[AISetting, dict[str, ProviderConfig | None], dict[str, RuntimeConfig]]:
        ai = await get_ai_settings(db, user_id)
        rows = (await db.execute(select(ProviderConfig).where(ProviderConfig.user_id == user_id))).scalars().all()
        by_provider: dict[str, ProviderConfig | None] = {name: None for name in PROVIDER_INFO}
        for row in rows:
            if row.provider in by_provider:
                by_provider[row.provider] = row
        configs = {name: self._config_from(name, by_provider.get(name), ai) for name in PROVIDER_INFO}
        return ai, by_provider, configs

    @staticmethod
    def _cloud_usable(cfg: RuntimeConfig) -> bool:
        if cfg.provider == "ollama" or not cfg.enabled:
            return False
        if cfg.provider == "custom":
            return bool(cfg.base_url)
        return bool(cfg.api_key and cfg.model)

    async def resolve_chain(self, db: AsyncSession, user: User | Any, *, allow_cloud: bool | None = None) -> list[RuntimeConfig]:
        user_id = user.id if hasattr(user, "id") else user
        ai, _, configs = await self.load_configs(db, user_id)
        local = configs["ollama"]
        clouds = [c for c in configs.values() if c.provider != "ollama" and self._cloud_usable(c)]
        order = list(ai.provider_order or [])
        clouds.sort(key=lambda c: order.index(c.provider) if c.provider in order else 100 + list(PROVIDER_INFO).index(c.provider))
        cloud_allowed = bool(ai.cloud_consent) and allow_cloud is not False

        if ai.mode == "cloud_preferred" and cloud_allowed:
            chain = clouds + ([local] if local.enabled and ai.fallback_enabled else [])
        elif ai.mode == "local_preferred" and cloud_allowed:
            chain = ([local] if local.enabled else []) + (clouds if ai.fallback_enabled else [])
        else:
            chain = [local] if local.enabled else []
        return chain

    # ------------------------------------------------------------------ health cache
    def cached_health(self, key: str, ttl: float = 20.0) -> Any | None:
        hit = self._health_cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        return None

    def set_cached_health(self, key: str, value: Any) -> None:
        self._health_cache[key] = (time.time(), value)

    def invalidate_health(self, user_id) -> None:
        prefix = str(user_id)
        for k in list(self._health_cache):
            if k.startswith(prefix):
                self._health_cache.pop(k, None)

    # ------------------------------------------------------------------ inference
    async def complete(
        self,
        db: AsyncSession,
        user: User | Any,
        *,
        messages: list[LLMMessage | dict],
        schema: type[BaseModel] | None = None,
        task_type: str = "general",
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout_seconds: float | None = None,
        overall_timeout_seconds: float | None = None,
        allow_cloud: bool | None = None,
    ) -> LLMResult:
        user_id = user.id if hasattr(user, "id") else user
        chain = await self.resolve_chain(db, user_id, allow_cloud=allow_cloud)
        if not chain:
            raise ProviderChainError([{"provider": "none", "kind": "no_provider", "message": "No LLM provider is enabled or configured."}])

        msgs = _normalize_messages(messages)
        budget = float(overall_timeout_seconds or settings.llm_overall_timeout_seconds)
        started_overall = time.monotonic()
        max_attempts = max(1, settings.llm_max_attempts_per_provider)
        errors: list[dict] = []

        for idx, cfg in enumerate(chain):
            key = f"{user_id}:{cfg.provider}"
            if not self.breakers.allow(key):
                err = {"provider": cfg.provider, "kind": "circuit_open", "message": "Circuit breaker is open after repeated failures.", "retryable": True}
                errors.append(err)
                await self._safe_log(db, user_id=user_id, provider=cfg.provider, model=cfg.model, task_type=task_type,
                                     success=False, error="circuit_open", fallback_used=idx > 0)
                continue
            provider = ChatModelProvider(cfg)
            attempt = 0
            while attempt < max_attempts:
                attempt += 1
                remaining = budget - (time.monotonic() - started_overall)
                if remaining <= 1.0:
                    errors.append({"provider": cfg.provider, "kind": "timeout", "message": "Overall LLM time budget exhausted.", "retryable": False})
                    break
                call_timeout = min(float(cfg.timeout_seconds), max(3.0, remaining))
                if timeout_seconds:
                    call_timeout = min(call_timeout, float(timeout_seconds))
                attempt_started = time.perf_counter()
                try:
                    result = await provider.complete(
                        msgs, schema=schema, temperature=temperature, max_tokens=max_tokens, timeout=call_timeout
                    )
                    result.fallback_used = idx > 0
                    result.attempts = attempt
                    self.breakers.record_success(key)
                    await self._safe_log(
                        db, user_id=user_id, provider=result.provider, model=result.model, task_type=task_type,
                        success=True, error=None, prompt_tokens=result.prompt_tokens,
                        completion_tokens=result.completion_tokens, latency_ms=result.latency_ms, fallback_used=result.fallback_used,
                    )
                    return result
                except ProviderError as err:
                    errors.append(err.as_dict())
                    remaining = budget - (time.monotonic() - started_overall)
                    # A model that ran out of time is slow, not flaky: move on instead of doubling the wait.
                    too_slow = err.kind == "timeout"
                    if attempt < max_attempts and err.retryable and not too_slow and remaining > 2.0:
                        delay = min(2.0, 0.35 * (2 ** (attempt - 1))) + random.uniform(0, 0.15)
                        log.info("llm_retry", provider=cfg.provider, kind=err.kind, attempt=attempt, delay=round(delay, 2))
                        await asyncio.sleep(delay)
                        continue
                    self.breakers.record_failure(key, f"{err.kind}: {err.message}")
                    await self._safe_log(
                        db, user_id=user_id, provider=cfg.provider, model=cfg.model, task_type=task_type,
                        success=False, error=f"{err.kind}: {err.message}"[:500],
                        latency_ms=int((time.perf_counter() - attempt_started) * 1000), fallback_used=idx > 0,
                    )
                    break
        raise ProviderChainError(errors)

    async def _safe_log(self, db: AsyncSession, **kwargs) -> None:
        try:
            prompt_tokens = int(kwargs.get("prompt_tokens") or 0)
            completion_tokens = int(kwargs.get("completion_tokens") or 0)
            kwargs["total_tokens"] = prompt_tokens + completion_tokens
            row = AIUsageLog(**kwargs)
            db.add(row)
            await db.commit()
        except Exception as exc:  # noqa: BLE001
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
            log.warning("ai_usage_log_failed", error=str(exc))


router = LLMRouter()
