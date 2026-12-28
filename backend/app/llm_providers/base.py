from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class LLMMessage:
    role: str  # system | user | assistant
    content: str


@dataclass
class RuntimeConfig:
    provider: str
    model: str
    base_url: str | None = None
    api_key: str = ""
    temperature: float = 0.2
    timeout_seconds: float = 45.0
    max_tokens: int = 1200
    enabled: bool = True
    is_local: bool = False
    suggested_model: str | None = None
    config_id: uuid.UUID | None = None


@dataclass
class LLMResult:
    text: str = ""
    parsed: Any = None
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    fallback_used: bool = False
    attempts: int = 1


@dataclass
class HealthResult:
    ok: bool
    status: str  # healthy | degraded | unavailable | unconfigured | auth_error | model_missing
    detail: str
    latency_ms: int | None = None
    models: list[str] = field(default_factory=list)


class ProviderError(Exception):
    def __init__(
        self,
        message: str,
        *,
        kind: str = "provider_error",
        retryable: bool = False,
        provider: str = "",
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.retryable = retryable
        self.provider = provider
        self.status_code = status_code

    def as_dict(self) -> dict:
        return {
            "provider": self.provider,
            "kind": self.kind,
            "message": self.message[:400],
            "retryable": self.retryable,
            "status_code": self.status_code,
        }


class ProviderChainError(Exception):
    def __init__(self, errors: list[dict]) -> None:
        self.errors = errors
        summary = "; ".join(f"{e.get('provider')}: {e.get('message')}" for e in errors[-3:]) or "no providers configured"
        super().__init__(summary)

    def summary(self) -> str:
        return str(self)


class BaseLLMProvider(ABC):
    name: str = "base"

    def __init__(self, cfg: RuntimeConfig) -> None:
        self.cfg = cfg

    @abstractmethod
    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        schema: type | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
    ) -> LLMResult:
        raise NotImplementedError

    @abstractmethod
    async def health(self) -> HealthResult:
        raise NotImplementedError

    async def list_models(self) -> list[str]:
        return (await self.health()).models
