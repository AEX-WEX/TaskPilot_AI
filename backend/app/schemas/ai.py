"""Request and response shapes for AI settings, providers and usage (routes/ai.py).

In the ``...Update`` schemas every field is optional; only the fields that were sent are changed.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class AISettingsOut(BaseModel):
    mode: str = "local_only"
    # The model asked first with the current settings.
    active_model: str | None = None
    local_model: str = "qwen3:4b"
    temperature: float = 0.2
    timeout_seconds: int = 45
    max_tokens: int = 1200
    fallback_enabled: bool = True
    cloud_consent: bool = False
    provider_order: list[str] = Field(default_factory=list)
    embedding_enabled: bool = True


# The limits keep the values within a sensible range for model calls.
class AISettingsUpdate(BaseModel):
    mode: Literal["local_only", "cloud_preferred", "local_preferred"] | None = None
    local_model: str | None = Field(default=None, max_length=160)
    temperature: float | None = Field(default=None, ge=0.0, le=1.5)
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)
    max_tokens: int | None = Field(default=None, ge=64, le=32000)
    fallback_enabled: bool | None = None
    cloud_consent: bool | None = None
    provider_order: list[str] | None = None
    embedding_enabled: bool | None = None


# One provider as shown in Settings. It never holds the real key, only a masked one.
class ProviderConfigOut(BaseModel):
    provider: str
    label: str
    is_local: bool
    enabled: bool
    configured: bool
    model: str | None = None
    base_url: str | None = None
    has_api_key: bool = False
    api_key_masked: str | None = None
    temperature: float | None = None
    timeout_seconds: int | None = None
    max_tokens: int | None = None
    requires_api_key: bool = True
    default_base_url: str | None = None
    suggested_model: str | None = None
    health: dict[str, Any] = Field(default_factory=dict)
    # Circuit breaker state: a provider that keeps failing is skipped for a while.
    circuit: dict[str, Any] = Field(default_factory=dict)
    # True when the current mode would actually use this provider.
    in_active_chain: bool = False


# An empty api_key keeps the stored key. Use clear_api_key to remove it.
class ProviderUpdate(BaseModel):
    enabled: bool | None = None
    model: str | None = Field(default=None, max_length=160)
    base_url: str | None = Field(default=None, max_length=400)
    api_key: str | None = Field(default=None, max_length=500)
    clear_api_key: bool = False
    temperature: float | None = Field(default=None, ge=0.0, le=1.5)
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)
    max_tokens: int | None = Field(default=None, ge=16, le=32000)


# Unsaved values to test. Fields left out use the saved ones. deep also asks the model for a short reply.
class ProviderTestIn(BaseModel):
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None
    deep: bool = False


class ProviderTestOut(BaseModel):
    provider: str
    ok: bool
    status: str
    detail: str
    latency_ms: int | None = None
    models: list[str] = Field(default_factory=list)
    checked_at: datetime
    deep_ok: bool | None = None
    deep_detail: str | None = None


class AIUsageSummaryOut(BaseModel):
    workflow_costs: list[dict[str, Any]] = Field(default_factory=list)
    approval_count: int = 0
    approval_rate: float | None = None
    p50_latency_ms: int | None = None
    p95_latency_ms: int | None = None
    tokens_per_success: float | None = None
    total_calls: int = 0
    successful_calls: int = 0
    failed_calls: int = 0
    fallback_calls: int = 0
    total_tokens: int = 0
    avg_latency_ms: float = 0.0
    by_provider: list[dict[str, Any]] = Field(default_factory=list)
    by_task: list[dict[str, Any]] = Field(default_factory=list)
    recent: list[dict[str, Any]] = Field(default_factory=list)
    circuit_states: dict[str, Any] = Field(default_factory=dict)
