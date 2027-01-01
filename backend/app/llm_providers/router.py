"""Provider resolution, fallback chain, circuit breakers, retries and usage logging.

Every AI feature calls ``router.complete``. It decides which of the user's providers to use and moves
to the next one on failure. The calls themselves are made by ``providers.py``.
"""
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
from app.core.tracing import generation, traced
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


# Failure count of one provider for one user. opened_at is set while the provider is being skipped.
@dataclass
class BreakerState:
    failures: int = 0
    opened_at: float | None = None
    last_error: str | None = None


# After several failures in a row a provider is skipped for a while, so users do not wait on something
# that is down. State is in memory: it resets on restart and each process has its own.
class CircuitBreakers:
    def __init__(self, threshold: int | None = None, cooldown_seconds: int | None = None) -> None:
        self.threshold = threshold or settings.circuit_failure_threshold
        self.cooldown = cooldown_seconds or settings.circuit_cooldown_seconds
        self._states: dict[str, BreakerState] = {}

    def _state(self, key: str) -> BreakerState:
        return self._states.setdefault(key, BreakerState())

    def allow(self, key: str) -> bool:
        """False while the provider is in its cooldown time."""
        st = self._state(key)
        if st.opened_at is None:
            return True
        if time.monotonic() - st.opened_at >= self.cooldown:
            # The failure count is kept, so one more failure opens the breaker again at once.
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
        """Current state for the settings screen."""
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
        """Forget old failures, for example after the user changed the provider settings."""
        self._states.pop(key, None)


def _normalize_messages(messages: list[LLMMessage | dict]) -> list[LLMMessage]:
    """Accept dicts or plain values as messages, so prompt builders do not need LLMMessage."""
    out: list[LLMMessage] = []
    for m in messages:
        if isinstance(m, LLMMessage):
            out.append(m)
        elif isinstance(m, dict):
            out.append(LLMMessage(role=str(m.get("role", "user")), content=str(m.get("content", ""))))
        else:
            out.append(LLMMessage(role="user", content=str(m)))
    return out


# Picks which providers to try for a user, calls them in order and logs the usage. All AI features use
# the one shared instance at the bottom of this file.
class LLMRouter:
    def __init__(self) -> None:
        self.breakers = CircuitBreakers()
        # key -> (time saved, result). Filled by services/ai_config.py.
        self._health_cache: dict[str, tuple[float, Any]] = {}

    # ------------------------------------------------------------------ chain resolution
    @staticmethod
    def _config_from(provider: str, row: ProviderConfig | None, ai: AISetting) -> RuntimeConfig:
        """Merge saved provider settings, general AI settings and the registry defaults, in that order.

        Decrypts the API key. Without a saved row only Ollama counts as enabled.
        """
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
        """Load the AI settings, the saved row per provider (or None) and the merged config per provider."""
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
        """True when a cloud provider is switched on and has what it needs to be called."""
        if cfg.provider == "ollama" or not cfg.enabled:
            return False
        if cfg.provider == "custom":
            return bool(cfg.base_url)
        return bool(cfg.api_key and cfg.model)

    async def resolve_chain(self, db: AsyncSession, user: User | Any, *, allow_cloud: bool | None = None) -> list[RuntimeConfig]:
        """Return the providers to try, in order. May be empty.

        Privacy rule: cloud providers (everything except Ollama, also "custom") are only included when
        the user gave consent and the caller did not pass ``allow_cloud=False``. The mode setting decides whether local or cloud goes first.
        """
        user_id = user.id if hasattr(user, "id") else user
        ai, _, configs = await self.load_configs(db, user_id)
        local = configs["ollama"]
        clouds = [c for c in configs.values() if c.provider != "ollama" and self._cloud_usable(c)]
        order = list(ai.provider_order or [])
        # The user's own order first. Providers not in it come after (100+), in registry order.
        clouds.sort(key=lambda c: order.index(c.provider) if c.provider in order else 100 + list(PROVIDER_INFO).index(c.provider))
        cloud_allowed = bool(ai.cloud_consent) and allow_cloud is not False

        if ai.mode == "cloud_preferred" and cloud_allowed:
            chain = clouds + ([local] if local.enabled and ai.fallback_enabled else [])
        elif ai.mode == "local_preferred" and cloud_allowed:
            chain = ([local] if local.enabled else []) + (clouds if ai.fallback_enabled else [])
        # Local only, or a cloud mode without consent.
        else:
            chain = [local] if local.enabled else []
        return chain

    # ------------------------------------------------------------------ health cache
    def cached_health(self, key: str, ttl: float = 20.0) -> Any | None:
        """Recent health result, or None. Avoids testing every provider each time the settings screen loads."""
        hit = self._health_cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        return None

    def set_cached_health(self, key: str, value: Any) -> None:
        self._health_cache[key] = (time.time(), value)

    def invalidate_health(self, user_id) -> None:
        """Drop the cached results of one user (keys start with the user id)."""
        prefix = str(user_id)
        for k in list(self._health_cache):
            if k.startswith(prefix):
                self._health_cache.pop(k, None)

    # ------------------------------------------------------------------ inference
    @traced("model.request")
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
        """Get an answer from the first provider that works.

        Tries the chain in order, with short retries, inside one overall time budget. Every outcome is
        logged to AIUsageLog, and that log step COMMITS the caller's session (see ``_safe_log``).
        Raises ProviderChainError when nothing worked; callers then use the built-in rules.
        """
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
            # Breakers are per user, because each user has their own keys and URLs.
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
                # A second or less is not enough for a useful answer.
                if remaining <= 1.0:
                    errors.append({"provider": cfg.provider, "kind": "timeout", "message": "Overall LLM time budget exhausted.", "retryable": False})
                    break
                # Limit the call to the provider's own timeout and the budget that is left (but at least 3 seconds).
                call_timeout = min(float(cfg.timeout_seconds), max(3.0, remaining))
                if timeout_seconds:
                    call_timeout = min(call_timeout, float(timeout_seconds))
                attempt_started = time.perf_counter()
                try:
                    with generation(cfg, msgs, workflow=task_type,
                              attempt=attempt, retry=attempt > 1, fallback=idx > 0) as record_result:
                        result = await provider.complete(
                            msgs, schema=schema, temperature=temperature, max_tokens=max_tokens, timeout=call_timeout
                        )
                        record_result(result)
                    # True when an earlier provider in the chain was skipped or failed.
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
                        # Wait a bit longer each time. The random part keeps parallel requests from retrying together.
                        delay = min(2.0, 0.35 * (2 ** (attempt - 1))) + random.uniform(0, 0.15)
                        log.info("llm_retry", provider=cfg.provider, kind=err.kind, attempt=attempt, delay=round(delay, 2))
                        await asyncio.sleep(delay)
                        continue
                    # Give up on this provider: count one failure (not one per retry) and go to the next.
                    self.breakers.record_failure(key, f"{err.kind}: {err.message}")
                    await self._safe_log(
                        db, user_id=user_id, provider=cfg.provider, model=cfg.model, task_type=task_type,
                        success=False, error=f"{err.kind}: {err.message}"[:500],
                        latency_ms=int((time.perf_counter() - attempt_started) * 1000), fallback_used=idx > 0,
                    )
                    break
        raise ProviderChainError(errors)

    async def _safe_log(self, db: AsyncSession, **kwargs) -> None:
        """Save one usage row. A logging problem must never break the user's request.

        It commits on the given session, so pending changes of the caller are saved too; on an error it
        rolls them back. Call the router before making changes that must stay uncommitted.
        """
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


# Shared instance: breakers and health cache only work when everyone uses the same one.
router = LLMRouter()
