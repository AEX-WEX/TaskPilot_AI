"""AI settings, provider configuration, consent gating, routing/fallback/usage and mocked-LLM flows.

No test here calls a real model: ``fake_health`` replaces the reachability check and tests that need a
reply patch ``ChatModelProvider.complete``. Key rules: cloud providers are used only with the user's consent, API keys
are never returned, and every AI feature still works through the rules when the model fails.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone

import pytest

from tests.conftest import API, signup

# A fake key; tests search responses and the database for it to prove that it does not leak.
SECRET_KEY = "sk-live-1234567890abcdef"


@pytest.fixture
def fake_health(monkeypatch):
    """Replace network health probes with deterministic in-process results."""
    from app.llm_providers.base import HealthResult
    from app.llm_providers.providers import ChatModelProvider

    calls: list[str] = []

    async def _health(self):
        calls.append(self.cfg.provider)
        if self.cfg.provider == "ollama":
            return HealthResult(True, "healthy", "Ollama reachable — 2 model(s) available.", 12, ["qwen3:4b", "llama3:latest"])
        if self.cfg.api_key == "sk-bad":
            return HealthResult(False, "auth_error", "The API key was rejected.", 20)
        if self.cfg.provider != "custom" and not self.cfg.api_key:
            return HealthResult(False, "unconfigured", "Add an API key to use this provider.")
        return HealthResult(
            True, "healthy", "Endpoint reachable — 1 model(s).", 15, [self.cfg.model or "some-model"]
        )

    monkeypatch.setattr(ChatModelProvider, "health", _health)
    return calls


async def _load_user(user_id: str):
    """Return an open database session and the user, for calling the router directly. The caller closes the session."""
    from app.core.db import SessionLocal
    from app.models.user import User

    db = SessionLocal()
    u = await db.get(User, uuid.UUID(user_id))
    assert u is not None
    return db, u


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

async def test_ai_settings_defaults_and_updates(client, user, fake_health):
    res = await client.get(f"{API}/ai/settings")
    assert res.status_code == 200, res.text
    default = res.json()
    assert default == {
        "mode": "local_only",
        "active_model": None,  # the signup helper switches Ollama off
        "local_model": "qwen3:4b",
        "temperature": 0.2,
        "timeout_seconds": 45,
        "max_tokens": 1200,
        "fallback_enabled": True,
        "cloud_consent": False,
        "provider_order": [],
        "embedding_enabled": True,
    }

    upd = await client.patch(
        f"{API}/ai/settings",
        json={
            "mode": "local_preferred",
            "local_model": "llama3.2:3b",
            "temperature": 0.4,
            "timeout_seconds": 30,
            "max_tokens": 900,
            "fallback_enabled": False,
            "cloud_consent": True,
            # Ollama is implicit (always local); unknown names and duplicates are dropped.
            "provider_order": ["openai", "ollama", "groq", "not-a-provider", "openai", "gemini"],
            "embedding_enabled": False,
        },
    )
    assert upd.status_code == 200, upd.text
    body = upd.json()
    assert body["mode"] == "local_preferred" and body["local_model"] == "llama3.2:3b"
    assert body["temperature"] == 0.4 and body["timeout_seconds"] == 30 and body["max_tokens"] == 900
    assert body["fallback_enabled"] is False and body["cloud_consent"] is True
    assert body["provider_order"] == ["openai", "groq", "gemini"]
    assert body["embedding_enabled"] is False

    # Changing the local model also updates the Ollama provider row.
    providers = {p["provider"]: p for p in (await client.get(f"{API}/ai/providers")).json()}
    assert providers["ollama"]["model"] == "llama3.2:3b"

    # Partial update leaves everything else alone.
    part = (await client.patch(f"{API}/ai/settings", json={"mode": "cloud_preferred"})).json()
    assert part["mode"] == "cloud_preferred" and part["local_model"] == "llama3.2:3b" and part["cloud_consent"] is True
    persisted = (await client.get(f"{API}/ai/settings")).json()
    assert persisted == part

    # Validation.
    assert (await client.patch(f"{API}/ai/settings", json={"mode": "turbo"})).status_code == 422
    assert (await client.patch(f"{API}/ai/settings", json={"temperature": 2.0})).status_code == 422
    assert (await client.patch(f"{API}/ai/settings", json={"timeout_seconds": 2})).status_code == 422
    assert (await client.patch(f"{API}/ai/settings", json={"max_tokens": 10})).status_code == 422
    blank_model = await client.patch(f"{API}/ai/settings", json={"local_model": "   "})
    assert blank_model.status_code == 400 and blank_model.json()["error"]["code"] == "bad_request"

    # Another user's settings are independent.
    other = await signup(email="ai-other@example.com", name="Other Pilot")
    try:
        other_settings = (await other["client"].get(f"{API}/ai/settings")).json()
        assert other_settings["mode"] == "local_only" and other_settings["local_model"] == "qwen3:4b"
        assert other_settings["cloud_consent"] is False
    finally:
        await other["client"].aclose()


# ---------------------------------------------------------------------------
# Provider configuration
# ---------------------------------------------------------------------------

async def test_provider_overview_upsert_masking_and_reset(client, user, fake_health):
    # The signup helper switches Ollama off for rule-only tests; turn it back on like a normal user.
    assert (await client.put(f"{API}/ai/providers/ollama", json={"enabled": True})).status_code == 200
    listing = await client.get(f"{API}/ai/providers")
    assert listing.status_code == 200, listing.text
    by_name = {p["provider"]: p for p in listing.json()}
    assert list(by_name) == ["ollama", "openai", "gemini", "anthropic", "groq", "openrouter", "nvidia", "custom"]
    assert by_name["ollama"]["is_local"] is True and by_name["ollama"]["requires_api_key"] is False
    # Reachable through the (faked) health check and in the local chain.
    assert by_name["ollama"]["enabled"] is True
    assert by_name["ollama"]["health"]["ok"] is True and by_name["ollama"]["health"]["status"] == "healthy"
    assert by_name["ollama"]["in_active_chain"] is True
    assert by_name["ollama"]["suggested_model"] == "qwen3:4b"

    for name in ("openai", "gemini", "anthropic", "groq", "openrouter", "nvidia", "custom"):
        p = by_name[name]
        assert p["enabled"] is False and p["configured"] is False and p["has_api_key"] is False
        assert p["in_active_chain"] is False
        assert p["health"]["status"] == "unconfigured" and p["health"]["ok"] is False
        assert p["requires_api_key"] is (name != "custom")
        assert "help" not in p  # response model keeps the payload tight
    assert by_name["custom"]["default_base_url"] is None
    assert by_name["openai"]["default_base_url"] == "https://api.openai.com/v1"

    # Unknown provider -> 404. Invalid base URL -> 400.
    unknown = await client.put(f"{API}/ai/providers/mystery", json={"enabled": True})
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "not_found"
    bad_url = await client.put(f"{API}/ai/providers/custom", json={"base_url": "localhost:1234/v1", "model": "x"})
    assert bad_url.status_code == 400 and bad_url.json()["error"]["code"] == "bad_request"
    bad_temp = await client.put(f"{API}/ai/providers/openai", json={"temperature": 5})
    assert bad_temp.status_code == 422

    # Configure OpenAI: key is encrypted at rest, masked in responses, and not active without consent.
    put = await client.put(
        f"{API}/ai/providers/openai",
        json={"enabled": True, "api_key": SECRET_KEY, "model": "gpt-4o-mini", "temperature": 0.3, "timeout_seconds": 40, "max_tokens": 1500},
    )
    assert put.status_code == 200, put.text
    openai = put.json()
    assert openai["enabled"] is True and openai["configured"] is True and openai["has_api_key"] is True
    assert openai["api_key_masked"].endswith("cdef") and "sk-live" not in openai["api_key_masked"]
    assert SECRET_KEY not in put.text
    assert openai["model"] == "gpt-4o-mini" and openai["temperature"] == 0.3 and openai["timeout_seconds"] == 40
    assert openai["health"]["ok"] is True and openai["health"]["status"] == "healthy"
    assert openai["in_active_chain"] is False, "a cloud provider must never be used without explicit consent"
    assert openai["circuit"]["state"] == "closed"

    # Read the row directly: the API never shows the stored value.
    from app.core.crypto import decrypt_secret
    from app.core.db import SessionLocal
    from app.models.user import ProviderConfig

    async with SessionLocal() as db:
        row = (
            await db.execute(
                select_provider(ProviderConfig, user["user"]["id"], "openai")
            )
        ).scalar_one()
        assert row.api_key_encrypted and SECRET_KEY not in row.api_key_encrypted
        assert row.api_key_encrypted != SECRET_KEY
        assert decrypt_secret(row.api_key_encrypted) == SECRET_KEY

    # Updating the model without re-sending the key keeps the stored key.
    keep = (await client.put(f"{API}/ai/providers/openai", json={"model": "gpt-4o"})).json()
    assert keep["has_api_key"] is True and keep["model"] == "gpt-4o" and keep["configured"] is True

    # Custom endpoint needs only a base URL + model.
    custom = (
        await client.put(
            f"{API}/ai/providers/custom",
            json={"enabled": True, "base_url": "http://127.0.0.1:1234/v1/", "model": "local-llm"},
        )
    ).json()
    assert custom["configured"] is True and custom["base_url"] == "http://127.0.0.1:1234/v1"
    assert custom["has_api_key"] is False

    # Clearing the key makes the provider unusable again.
    cleared = (await client.put(f"{API}/ai/providers/openai", json={"clear_api_key": True})).json()
    assert cleared["has_api_key"] is False and cleared["api_key_masked"] is None and cleared["configured"] is False
    assert cleared["health"]["status"] == "unconfigured"

    # DELETE resets a provider to defaults and clears the stored key.
    deleted = await client.delete(f"{API}/ai/providers/custom")
    assert deleted.status_code == 200, deleted.text
    reset = deleted.json()
    assert reset["provider"] == "custom" and reset["enabled"] is False and reset["configured"] is False
    assert reset["base_url"] is None and reset["model"] is None

    # Provider state is per-user.
    other = await signup(email="providers-other@example.com", name="Other Pilot")
    try:
        await other["client"].put(f"{API}/ai/providers/openai", json={"enabled": True, "api_key": "sk-other-key-9999", "model": "gpt-4o-mini"})
        mine = {p["provider"]: p for p in (await client.get(f"{API}/ai/providers")).json()}
        assert mine["openai"]["has_api_key"] is False and mine["openai"]["enabled"] is True  # row was cleared, not deleted
        assert mine["openai"]["configured"] is False
        theirs = {p["provider"]: p for p in (await other["client"].get(f"{API}/ai/providers")).json()}
        assert theirs["openai"]["has_api_key"] is True and theirs["openai"]["configured"] is True
    finally:
        await other["client"].aclose()


def select_provider(model, user_id, provider):
    """Query for one user's saved settings of one provider."""
    from sqlalchemy import select

    return select(model).where(model.user_id == uuid.UUID(user_id), model.provider == provider)


async def test_provider_test_models_and_health_cache(client, user, fake_health, monkeypatch):
    from app.llm_providers.base import LLMResult, ProviderError
    from app.llm_providers.providers import ChatModelProvider

    # Saved-config test for Ollama (with the faked health probe).
    res = await client.post(f"{API}/ai/providers/ollama/test", json={})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["provider"] == "ollama" and body["ok"] is True and body["status"] == "healthy"
    assert "qwen3:4b" in body["models"] and body["deep_ok"] is None and body["deep_detail"] is None
    assert body["latency_ms"] is not None and body["latency_ms"] >= 0

    # Model discovery.
    models = (await client.get(f"{API}/ai/providers/ollama/models")).json()
    assert models == {"provider": "ollama", "models": ["qwen3:4b", "llama3:latest"]}
    assert (await client.get(f"{API}/ai/providers/nope/models")).status_code == 404

    # Ad-hoc credentials can be tested without saving them.
    # First model call answers, the next one fails, to cover both results of a "deep" test (a real prompt).
    calls = {"n": 0}

    async def _complete(self, messages, *, schema=None, temperature=None, max_tokens=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return LLMResult(text="OK", provider="ollama", model=self.cfg.model, latency_ms=55)
        raise ProviderError("model exploded", kind="server", retryable=True, provider=self.cfg.provider)

    monkeypatch.setattr(ChatModelProvider, "complete", _complete)
    ok_deep = (await client.post(f"{API}/ai/providers/openai/test", json={"api_key": "sk-temp", "model": "gpt-4o-mini", "deep": True})).json()
    assert ok_deep["ok"] is True and ok_deep["deep_ok"] is True and "replied" in ok_deep["deep_detail"]
    # The ad-hoc key was not persisted.
    providers = {p["provider"]: p for p in (await client.get(f"{API}/ai/providers")).json()}
    assert providers["openai"]["has_api_key"] is False

    fail_deep = (await client.post(f"{API}/ai/providers/openai/test", json={"api_key": "sk-temp", "deep": True})).json()
    assert fail_deep["ok"] is False and fail_deep["status"] == "unavailable"
    assert fail_deep["deep_ok"] is False and "server" in fail_deep["deep_detail"]

    # Rejected key reported as auth_error.
    bad = (await client.post(f"{API}/ai/providers/openai/test", json={"api_key": "sk-bad"})).json()
    assert bad["ok"] is False and bad["status"] == "auth_error"


# ---------------------------------------------------------------------------
# Consent + chain resolution
# ---------------------------------------------------------------------------

async def test_cloud_consent_gates_chain_resolution(client, user, fake_health):
    from app.llm_providers.router import router as llm_router

    # Provider names in the order the router would try them.
    async def chain(**kwargs):
        db, u = await _load_user(user["user"]["id"])
        try:
            return [c.provider for c in await llm_router.resolve_chain(db, u, **kwargs)]
        finally:
            await db.close()

    # Ollama disabled by the signup helper and no clouds configured -> empty chain.
    assert await chain() == []

    assert (await client.put(f"{API}/ai/providers/ollama", json={"enabled": True})).status_code == 200
    assert await chain() == ["ollama"]

    # A key alone is never enough: no consent -> local only.
    await client.put(f"{API}/ai/providers/openai", json={"enabled": True, "api_key": SECRET_KEY, "model": "gpt-4o-mini"})
    assert await chain() == ["ollama"]
    await client.patch(f"{API}/ai/settings", json={"mode": "cloud_preferred"})
    assert await chain() == ["ollama"], "cloud_preferred without consent must fall back to local only"

    # Consent unlocks the requested mode.
    await client.patch(f"{API}/ai/settings", json={"cloud_consent": True})
    assert await chain() == ["openai", "ollama"]
    assert await chain(allow_cloud=False) == ["ollama"]

    await client.patch(f"{API}/ai/settings", json={"mode": "local_preferred"})
    assert await chain() == ["ollama", "openai"]

    await client.patch(f"{API}/ai/settings", json={"mode": "local_only"})
    assert await chain() == ["ollama"], "local_only ignores consented cloud providers"
    assert await chain(allow_cloud=True) == ["ollama"]

    # Fallback disabled: preferred provider only.
    await client.patch(f"{API}/ai/settings", json={"mode": "cloud_preferred", "fallback_enabled": False})
    assert await chain() == ["openai"]
    await client.patch(f"{API}/ai/settings", json={"mode": "local_preferred", "fallback_enabled": False})
    assert await chain() == ["ollama"]

    # Provider order and multiple clouds.
    await client.patch(f"{API}/ai/settings", json={"fallback_enabled": True})
    await client.put(f"{API}/ai/providers/groq", json={"enabled": True, "api_key": "gsk-1234567890", "model": "llama-3.1-8b-instant"})
    await client.put(f"{API}/ai/providers/gemini", json={"enabled": True, "api_key": "AIza-1234567890", "model": "gemini-2.0-flash"})
    # An enabled cloud provider without a key is skipped.
    await client.put(f"{API}/ai/providers/anthropic", json={"enabled": True})

    await client.patch(f"{API}/ai/settings", json={"mode": "cloud_preferred", "provider_order": ["gemini", "openai"]})
    assert await chain() == ["gemini", "openai", "groq", "ollama"]

    await client.patch(f"{API}/ai/settings", json={"mode": "local_preferred"})
    assert await chain() == ["ollama", "gemini", "openai", "groq"]

    # Local disabled + cloud preferred -> cloud only.
    await client.put(f"{API}/ai/providers/ollama", json={"enabled": False})
    await client.patch(f"{API}/ai/settings", json={"mode": "cloud_preferred"})
    assert await chain() == ["gemini", "openai", "groq"]
    # local_preferred with local disabled falls through to clouds.
    await client.patch(f"{API}/ai/settings", json={"mode": "local_preferred"})
    assert await chain() == ["gemini", "openai", "groq"]

    # Withdrawing consent immediately stops cloud usage.
    await client.put(f"{API}/ai/providers/ollama", json={"enabled": True})
    await client.patch(f"{API}/ai/settings", json={"cloud_consent": False})
    assert await chain() == ["ollama"]


# ---------------------------------------------------------------------------
# Router: retries, fallback, usage logging, circuit breaker
# ---------------------------------------------------------------------------

async def test_router_retries_fallback_and_usage_logging(client, user, fake_health, monkeypatch):
    from app.llm_providers.base import LLMResult, ProviderError
    from app.llm_providers.providers import ChatModelProvider
    from app.llm_providers.router import router as llm_router

    from app.core import tracing
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    tracer = TracerProvider()
    tracer.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "provider", tracer)
    monkeypatch.setattr(tracing.settings, "ai_token_prices", {"openai:gpt-4o-mini": (1, 2)})

    await client.patch(
        f"{API}/ai/settings", json={"mode": "local_preferred", "cloud_consent": True, "fallback_enabled": True}
    )
    await client.put(f"{API}/ai/providers/ollama", json={"enabled": True, "model": "qwen3:4b"})
    await client.put(f"{API}/ai/providers/openai", json={"enabled": True, "api_key": SECRET_KEY, "model": "gpt-4o-mini"})

    # Ollama always fails with a retryable error; OpenAI answers.
    calls: list[str] = []

    async def fake_complete(self, messages, *, schema=None, temperature=None, max_tokens=None, timeout=None):
        calls.append(self.cfg.provider)
        if self.cfg.provider == "ollama":
            raise ProviderError("Ollama overloaded", kind="server", retryable=True, provider="ollama", status_code=503)
        assert messages[0].content == "hello"
        return LLMResult(
            text="fallback answer", provider="openai", model=self.cfg.model, latency_ms=42, prompt_tokens=11, completion_tokens=7
        )

    monkeypatch.setattr(ChatModelProvider, "complete", fake_complete)
    monkeypatch.setattr(asyncio, "sleep", _instant_sleep)

    db, u = await _load_user(user["user"]["id"])
    try:
        res = await llm_router.complete(db, u, messages=[{"role": "user", "content": "hello"}], task_type="unit_test")
    finally:
        await db.close()

    # Local model was retried once (2 attempts), then the chain fell back to OpenAI.
    assert calls == ["ollama", "ollama", "openai"]
    assert res.text == "fallback answer" and res.provider == "openai" and res.model == "gpt-4o-mini"
    assert res.fallback_used is True and res.attempts == 1
    assert res.prompt_tokens == 11 and res.completion_tokens == 7

    # One usage row is written per provider round (retries inside a round are collapsed into its error).
    usage = (await client.get(f"{API}/ai/usage")).json()
    assert usage["total_calls"] == 2 and usage["successful_calls"] == 1 and usage["failed_calls"] == 1
    assert usage["fallback_calls"] == 1 and usage["total_tokens"] == 18
    by_provider = {p["provider"]: p for p in usage["by_provider"]}
    assert by_provider["ollama"] == {"provider": "ollama", "calls": 1, "success": 0, "tokens": 0, "avg_latency_ms": 0.0}
    assert by_provider["openai"]["calls"] == 1 and by_provider["openai"]["success"] == 1
    assert by_provider["openai"]["tokens"] == 18 and by_provider["openai"]["avg_latency_ms"] == 42.0
    assert sorted(usage["by_task"], key=lambda t: t["task_type"]) == [{"task_type": "unit_test", "calls": 2, "success": 1, "tokens": 18}]
    assert usage["avg_latency_ms"] == 42.0
    assert usage["p50_latency_ms"] == usage["p95_latency_ms"] == 42
    assert usage["tokens_per_success"] == 18
    assert usage["workflow_costs"] == [{"workflow": "unit_test", "usd": 0.000025, "unpriced": 0}]
    spans = [s for s in exporter.get_finished_spans() if s.name == "model.call"]
    assert [s.status.status_code.name for s in spans] == ["ERROR", "ERROR", "UNSET"]
    assert spans[1].attributes["retry"] and spans[2].attributes["fallback"]
    assert all("hello" not in s.to_json() and "overloaded" not in s.to_json() for s in spans)
    recent = usage["recent"]
    assert len(recent) == 2
    failed = [r for r in recent if not r["success"]]
    assert len(failed) == 1 and "server: Ollama overloaded" in failed[0]["error"] and failed[0]["provider"] == "ollama"
    ok = next(r for r in recent if r["success"])
    assert ok["provider"] == "openai" and ok["fallback_used"] is True and ok["task_type"] == "unit_test"
    # One failed provider round -> breaker closed but with a recorded failure.
    assert usage["circuit_states"]["ollama"]["state"] == "closed"
    assert usage["circuit_states"]["ollama"]["failures"] == 1

    # Usage is per-user and window-bounded.
    other = await signup(email="usage-other@example.com", name="Other Pilot")
    try:
        other_usage = (await other["client"].get(f"{API}/ai/usage")).json()
        assert other_usage["total_calls"] == 0 and other_usage["recent"] == [] and other_usage["by_provider"] == []
        assert (await client.get(f"{API}/ai/usage", params={"days": 0})).status_code == 422
        assert (await client.get(f"{API}/ai/usage", params={"days": 400})).status_code == 422
    finally:
        await other["client"].aclose()

    # No providers enabled at all -> clean ProviderChainError with no attempts.
    await client.patch(f"{API}/ai/settings", json={"mode": "local_only"})
    await client.put(f"{API}/ai/providers/ollama", json={"enabled": False})
    calls.clear()
    db, u = await _load_user(user["user"]["id"])
    try:
        with pytest.raises(_chain_error()) as excinfo:
            await llm_router.complete(db, u, messages=[{"role": "user", "content": "hello"}])
    finally:
        await db.close()
    assert calls == []
    assert excinfo.value.errors[0]["kind"] == "no_provider"


async def _instant_sleep(_seconds):
    """Replaces ``asyncio.sleep`` so the router's wait between retries takes no time."""
    return None


def _chain_error():
    """Imported late, like the other ``app`` imports in this file."""
    from app.llm_providers.base import ProviderChainError

    return ProviderChainError


async def test_circuit_breaker_skips_open_provider_and_recovers(client, user, fake_health, monkeypatch):
    from app.llm_providers.base import LLMResult, ProviderChainError, ProviderError
    from app.llm_providers.providers import ChatModelProvider
    from app.llm_providers.router import CircuitBreakers
    from app.llm_providers.router import router as llm_router

    # --- Unit: thresholds, opening, cooldown half-open probe and reset ---------------
    # The breaker stops calling a provider that keeps failing, and tries it again after a cooldown.
    cb = CircuitBreakers(threshold=2, cooldown_seconds=60)
    assert cb.allow("k") is True
    cb.record_failure("k", "first")
    assert cb.allow("k") is True and cb.snapshot("k")["state"] == "closed" and cb.snapshot("k")["failures"] == 1
    cb.record_failure("k", "second")
    assert cb.allow("k") is False
    snap = cb.snapshot("k")
    assert snap["state"] == "open" and snap["failures"] == 2 and snap["last_error"] == "second"
    assert 1 <= snap["retry_in_seconds"] <= 60
    # Simulate the cooldown elapsing: a single half-open probe is allowed and success closes the breaker.
    cb._states["k"].opened_at = time.monotonic() - 61
    assert cb.allow("k") is True, "after the cooldown a single probe request is allowed"
    cb.record_success("k")
    assert cb.snapshot("k") == {"state": "closed", "failures": 0, "last_error": None, "retry_in_seconds": 0}

    # --- Integration: three failed rounds open the breaker --------------------------
    assert (await client.put(f"{API}/ai/providers/ollama", json={"enabled": True})).status_code == 200
    mode = {"fail": True}
    calls: list[str] = []

    async def fake_complete(self, messages, *, schema=None, temperature=None, max_tokens=None, timeout=None):
        calls.append(self.cfg.provider)
        if mode["fail"]:
            # Non-retryable auth error: exactly one attempt per router call.
            raise ProviderError("The API key was rejected.", kind="auth", retryable=False, provider=self.cfg.provider, status_code=401)
        return LLMResult(text="recovered", provider=self.cfg.provider, model=self.cfg.model, latency_ms=9)

    monkeypatch.setattr(ChatModelProvider, "complete", fake_complete)
    monkeypatch.setattr(asyncio, "sleep", _instant_sleep)

    for i in range(3):
        db, u = await _load_user(user["user"]["id"])
        try:
            with pytest.raises(ProviderChainError) as excinfo:
                await llm_router.complete(db, u, messages=[{"role": "user", "content": "ping"}], task_type="breaker")
        finally:
            await db.close()
        assert excinfo.value.errors[0]["kind"] == "auth" and excinfo.value.errors[0]["retryable"] is False
    assert calls == ["ollama"] * 3, "non-retryable errors must not be retried"
    # Breakers are kept per user and provider, so one user's bad key does not block others.
    key = f"{user['user']['id']}:ollama"
    assert llm_router.breakers.snapshot(key)["state"] == "open" and llm_router.breakers.snapshot(key)["failures"] == 3

    # Fourth call: short-circuited before any network attempt.
    db, u = await _load_user(user["user"]["id"])
    try:
        with pytest.raises(ProviderChainError) as excinfo:
            await llm_router.complete(db, u, messages=[{"role": "user", "content": "ping"}], task_type="breaker")
    finally:
        await db.close()
    assert calls == ["ollama"] * 3
    assert excinfo.value.errors[0]["kind"] == "circuit_open"

    usage = (await client.get(f"{API}/ai/usage")).json()
    assert usage["circuit_states"]["ollama"]["state"] == "open"
    # 3 failed rounds + 1 short-circuited call = 4 failed usage rows, still zero attempts to the model.
    assert usage["total_calls"] == 4 and usage["failed_calls"] == 4 and usage["successful_calls"] == 0
    assert any(r["error"] == "circuit_open" for r in usage["recent"])

    # After the cooldown the breaker probes, succeeds, and closes again.
    # Move the opening time back instead of waiting for the real cooldown.
    llm_router.breakers._states[key].opened_at = time.monotonic() - llm_router.breakers.cooldown - 1
    mode["fail"] = False
    db, u = await _load_user(user["user"]["id"])
    try:
        ok = await llm_router.complete(db, u, messages=[{"role": "user", "content": "ping"}], task_type="breaker")
    finally:
        await db.close()
    assert ok.text == "recovered" and calls == ["ollama"] * 4
    assert llm_router.breakers.snapshot(key)["state"] == "closed" and llm_router.breakers.snapshot(key)["failures"] == 0
    usage = (await client.get(f"{API}/ai/usage")).json()
    assert usage["successful_calls"] == 1 and usage["circuit_states"]["ollama"]["state"] == "closed"


# A timeout is not retried: the router goes straight on to the next provider.
async def test_nvidia_is_asked_first_and_a_slow_reply_falls_back_to_local(client, user, fake_health, monkeypatch):
    from app.llm_providers.base import LLMResult, ProviderError
    from app.llm_providers.providers import ChatModelProvider
    from app.llm_providers.router import router as llm_router

    await client.put(f"{API}/ai/providers/ollama", json={"enabled": True})
    saved = (await client.put(f"{API}/ai/providers/nvidia", json={"enabled": True, "api_key": SECRET_KEY})).json()
    assert saved["base_url"] == "https://integrate.api.nvidia.com/v1" and SECRET_KEY not in str(saved)
    assert (await client.get(f"{API}/ai/settings")).json()["active_model"] == "qwen3:4b"  # not used without consent
    on = (await client.patch(f"{API}/ai/settings", json={"mode": "cloud_preferred", "cloud_consent": True})).json()
    assert on["active_model"] == saved["model"]
    calls: list[str] = []

    async def fake(self, messages, **kwargs):
        calls.append(self.cfg.provider)
        if self.cfg.provider == "nvidia":
            raise ProviderError("The provider timed out.", kind="timeout", retryable=True, provider="nvidia")
        return LLMResult(text="hi", provider="ollama", model=self.cfg.model)

    monkeypatch.setattr(ChatModelProvider, "complete", fake)
    db, u = await _load_user(user["user"]["id"])
    try:
        res = await llm_router.complete(db, u, messages=[{"role": "user", "content": "hi"}], task_type="chat")
    finally:
        await db.close()
    assert calls == ["nvidia", "ollama"] and res.fallback_used


async def test_slow_local_model_is_not_asked_twice(client, user, fake_health, monkeypatch):
    from app.llm_providers.base import ProviderChainError, ProviderError
    from app.llm_providers.providers import ChatModelProvider
    from app.llm_providers.router import router as llm_router

    await client.put(f"{API}/ai/providers/ollama", json={"enabled": True})
    calls: list[str] = []

    async def too_slow(self, messages, **kwargs):
        calls.append(self.cfg.provider)
        raise ProviderError("The provider timed out.", kind="timeout", retryable=True, provider="ollama")

    monkeypatch.setattr(ChatModelProvider, "complete", too_slow)
    db, u = await _load_user(user["user"]["id"])
    try:
        with pytest.raises(ProviderChainError):
            await llm_router.complete(db, u, messages=[{"role": "user", "content": "hi"}], task_type="slow")
    finally:
        await db.close()
    assert calls == ["ollama"]


def test_plan_prompt_spells_out_weekdays_in_local_time():
    from app.agents.prompts import upcoming_dates

    text = upcoming_dates(datetime(2026, 12, 30, 20, 0, tzinfo=timezone.utc), "Asia/Kolkata")  # already the 31st there
    assert "Friday = 2027-01-01" in text and "2027-01-01T17:00:00+05:30" in text


async def test_retryable_errors_exhaust_attempts_then_try_next_provider(client, user, fake_health, monkeypatch):
    """When every provider fails, the error lists each attempt and the usage log records them."""
    from app.llm_providers.base import ProviderError, ProviderChainError
    from app.llm_providers.providers import ChatModelProvider
    from app.llm_providers.router import router as llm_router

    await client.patch(f"{API}/ai/settings", json={"mode": "cloud_preferred", "cloud_consent": True})
    await client.put(f"{API}/ai/providers/ollama", json={"enabled": True})
    await client.put(f"{API}/ai/providers/openai", json={"enabled": True, "api_key": SECRET_KEY, "model": "gpt-4o-mini"})

    calls: list[str] = []

    async def fake_complete(self, messages, *, schema=None, temperature=None, max_tokens=None, timeout=None):
        calls.append(self.cfg.provider)
        if self.cfg.provider == "openai":
            raise ProviderError("rate limited", kind="rate_limit", retryable=True, provider="openai", status_code=429)
        raise ProviderError("connection refused", kind="connection", retryable=True, provider="ollama")

    monkeypatch.setattr(ChatModelProvider, "complete", fake_complete)
    monkeypatch.setattr(asyncio, "sleep", _instant_sleep)

    db, u = await _load_user(user["user"]["id"])
    try:
        with pytest.raises(ProviderChainError) as excinfo:
            await llm_router.complete(db, u, messages=[{"role": "user", "content": "hi"}], task_type="all_fail")
    finally:
        await db.close()

    assert calls == ["openai", "openai", "ollama", "ollama"]
    kinds = [e["kind"] for e in excinfo.value.errors]
    assert kinds == ["rate_limit", "rate_limit", "connection", "connection"]
    # One breaker failure per provider (not per retry).
    for name in ("openai", "ollama"):
        assert llm_router.breakers.snapshot(f"{user['user']['id']}:{name}")["failures"] == 1

    usage = (await client.get(f"{API}/ai/usage")).json()
    # 2 attempts per provider, recorded as one failed usage row per provider round.
    assert usage["total_calls"] == 2 and usage["failed_calls"] == 2 and usage["successful_calls"] == 0
    assert usage["fallback_calls"] == 0
    providers = sorted(r["provider"] for r in usage["recent"])
    assert providers == ["ollama", "openai"]
    errors = {r["provider"]: r["error"] for r in usage["recent"]}
    assert errors["openai"].startswith("rate_limit:") and errors["ollama"].startswith("connection:")


# ---------------------------------------------------------------------------
# Mocked-LLM product flows (extraction, drafting, JD parsing, summaries)
# ---------------------------------------------------------------------------

async def test_ai_backed_capture_classifies_prioritizes_and_links_tasks(client, user, fake_health, monkeypatch):
    from app.agents.schemas import (
        ClassificationBatch,
        ClassificationItem,
        ExtractedTaskDraft,
        PriorityAssessment,
        PriorityItem,
        TaskExtraction,
    )
    from app.llm_providers.base import LLMResult
    from app.llm_providers.providers import ChatModelProvider

    await client.put(f"{API}/ai/providers/ollama", json={"enabled": True, "model": "qwen3:4b"})
    seen: list[tuple[str, str | None]] = []

    # Return a fixed answer for each pipeline step; the requested schema tells which step is asking.
    async def fake_complete(self, messages, *, schema=None, temperature=None, max_tokens=None, timeout=None):
        name = schema.__name__ if schema else None
        seen.append((self.cfg.provider, name))
        common = {"text": "{}", "provider": self.cfg.provider, "model": self.cfg.model, "latency_ms": 25, "prompt_tokens": 40, "completion_tokens": 25}
        if schema is TaskExtraction:
            return LLMResult(
                parsed=TaskExtraction(
                    tasks=[
                        ExtractedTaskDraft(
                            title="Draft the Q3 launch announcement",
                            description="Cover pricing and availability",
                            source_phrase="Draft the Q3 launch announcement",
                            due_expression="tomorrow at 5pm",
                            priority_hint=1,
                            estimate_minutes=45,
                            tags=["launch"],
                            subtasks=["Write the outline"],
                        ),
                        ExtractedTaskDraft(
                            title="Review the press release",
                            source_phrase="Review the press release",
                            depends_on_index=0,
                        ),
                    ]
                ),
                **common,
            )
        if schema is ClassificationBatch:
            return LLMResult(
                parsed=ClassificationBatch(
                    items=[
                        ClassificationItem(index=0, category_slug="professional-work", confidence=0.92, reason="Work launch deliverable"),
                        ClassificationItem(index=1, category_slug="professional-work", confidence=0.8, reason="Press work"),
                    ]
                ),
                **common,
            )
        if schema is PriorityAssessment:
            return LLMResult(
                parsed=PriorityAssessment(
                    items=[
                        PriorityItem(index=0, priority=1, reason="Due tomorrow afternoon"),
                        PriorityItem(index=1, priority=2, reason="Supports the launch"),
                    ]
                ),
                **common,
            )
        raise AssertionError(f"unexpected schema: {schema}")

    monkeypatch.setattr(ChatModelProvider, "complete", fake_complete)

    res = await client.post(
        f"{API}/assistant/capture",
        json={
            "text": "Draft the Q3 launch announcement tomorrow at 5pm and review the press release",
            "timezone": "UTC",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["used_ai"] is True and body["provider"] == "ollama"
    assert body["notes"] == []
    created = body["created"]
    assert len(created) == 2, created

    first, second = created
    assert first["title"] == "Draft the Q3 launch announcement"
    assert first["description"] == "Cover pricing and availability"
    assert first["category"]["slug"] == "professional-work"
    assert first["category_source"] == "ai"
    assert first["ai_suggested_priority"] == 1 and first["ai_priority_reason"] == "Due tomorrow afternoon"
    # The model's priority is applied with an explicit "ai" source so the UI can label it; it is never a manual override.
    assert first["priority_source"] == "ai" and first["priority_override"] is False
    assert first["estimate_minutes"] == 45 and {t["name"] for t in first["tags"]} == {"launch"}
    assert first["due_at"] is not None
    assert [s["title"] for s in first["subtasks"]] == ["Write the outline"]
    assert first["source"] == "nl"
    assert first["ai_meta"]["capture"]["used_ai"] is True
    assert first["ai_meta"]["capture"]["ai_used"] is True
    assert first["ai_meta"]["capture"]["provider"] == "ollama"

    # ``depends_on_index=0`` from the model became a real link to the first task.
    assert second["title"] == "Review the press release"
    assert second["category_source"] == "ai" and second["ai_suggested_priority"] == 2
    assert [d["id"] for d in second["depends_on"]] == [first["id"]]
    assert second["blocked"] is True

    assert seen[:3] == [("ollama", "TaskExtraction"), ("ollama", "ClassificationBatch"), ("ollama", "PriorityAssessment")]

    # The AI calls were logged against the user's usage summary.
    usage = (await client.get(f"{API}/ai/usage")).json()
    assert usage["total_calls"] == 3 and usage["successful_calls"] == 3
    assert {t["task_type"] for t in usage["by_task"]} == {"extract", "classify", "priority"}
    assert usage["total_tokens"] == 3 * 65


async def test_ai_backed_email_draft_jd_parsing_and_summary(client, user, fake_health, monkeypatch):
    from app.agents.schemas import EmailDraftContent, JDExtraction, SummaryContent
    from app.llm_providers.base import LLMResult
    from app.llm_providers.providers import ChatModelProvider

    await client.put(f"{API}/ai/providers/ollama", json={"enabled": True, "model": "qwen3:4b"})
    calls: list[str | None] = []

    # One fake answer per feature, chosen by the requested schema.
    async def fake_complete(self, messages, *, schema=None, temperature=None, max_tokens=None, timeout=None):
        calls.append(schema.__name__ if schema else None)
        common = {"provider": self.cfg.provider, "model": self.cfg.model, "latency_ms": 30, "prompt_tokens": 50, "completion_tokens": 40}
        if schema is EmailDraftContent:
            return LLMResult(
                parsed=EmailDraftContent(
                    to_email=None,
                    subject="Application for Senior AI Engineer at Acme Robotics",
                    body="Dear Dana,\n\nI am excited to apply for the Senior AI Engineer role. I have built RAG systems with LangGraph and FastAPI.\n\nBest,\nTest Pilot",
                ),
                text="{}",
                **common,
            )
        if schema is JDExtraction:
            # Company/role come from the model; missing fields are back-filled by the deterministic parser.
            return LLMResult(
                parsed=JDExtraction(
                    company="Acme AI Labs",
                    role="Staff Machine Learning Engineer",
                    summary="Build agentic products on top of LLMs.",
                    skills=["Python", "LangGraph", "RAG"],
                ),
                text="{}",
                **common,
            )
        if schema is SummaryContent:
            return LLMResult(
                parsed=SummaryContent(title="A steady week", summary="You shipped the invoice and kept the report moving."),
                text="{}",
                **common,
            )
        raise AssertionError(f"unexpected schema: {schema}")

    monkeypatch.setattr(ChatModelProvider, "complete", fake_complete)

    # --- Grounded email draft ------------------------------------------------------
    job = (
        await client.post(
            f"{API}/jobs",
            json={
                "company": "Acme Robotics",
                "role": "Senior AI Engineer",
                "stage": "applied",
                "recruiter_name": "Dana Scully",
                "recruiter_email": "dana@acmerobotics.example",
                "job_description": "We need a Senior AI Engineer with Python, LangGraph and RAG experience.",
            },
        )
    ).json()
    draft = (
        await client.post(f"{API}/jobs/{job['id']}/drafts/generate", json={"purpose": "application", "tone": "warm"})
    ).json()
    assert draft["generated_by"] == "ollama:qwen3:4b"
    assert draft["subject"] == "Application for Senior AI Engineer at Acme Robotics"
    assert draft["to_email"] == "dana@acmerobotics.example", "fallback recipient comes from the job record"
    assert draft["status"] == "draft" and draft["sent_at"] is None
    assert calls[-1] == "EmailDraftContent"
    notes = [e["note"] for e in (await client.get(f"{API}/jobs/{job['id']}")).json()["events"] if e["type"] == "email_drafted"]
    assert any("ollama" in (n or "") for n in notes)

    # --- JD parsing -----------------------------------------------------------------
    jd_text = (
        "Job Title: AI Engineer\nCompany: Placeholder Corp\nLocation: Remote (EU)\n"
        "Contact: jobs@acmeailabs.example\nApply: https://acmeailabs.example/jobs/123\n\n"
        "You will build LLM applications with Python, FastAPI and LangGraph.\n"
    )
    parsed = (await client.post(f"{API}/jobs/parse-jd", json={"text": jd_text})).json()
    assert parsed["provider"] == "ollama" and parsed["used_ai"] is True and parsed["model"] == "qwen3:4b"
    assert parsed["company"] == "Acme AI Labs" and parsed["role"] == "Staff Machine Learning Engineer"
    assert parsed["summary"] == "Build agentic products on top of LLMs."
    # Gaps filled from the deterministic parse rather than left blank.
    assert parsed["recruiter_email"] == "jobs@acmeailabs.example"
    assert parsed["application_link"] == "https://acmeailabs.example/jobs/123"
    assert parsed["location"].lower().startswith("remote")
    assert parsed["suggested_follow_up_days"] == 5
    assert parsed["errors"] == []

    # --- Summary ----------------------------------------------------------------------
    await client.post(f"{API}/tasks", json={"title": "Finish the report"})
    done = (await client.post(f"{API}/tasks", json={"title": "Send the invoice"})).json()
    await client.post(f"{API}/tasks/{done['id']}/complete")

    summary = (await client.get(f"{API}/analytics/summary", params={"period": "week", "ai": True})).json()
    assert summary["used_ai"] is True and summary["provider"] == "ollama" and summary["model"] == "qwen3:4b"
    assert summary["title"] == "A steady week"
    assert summary["summary"] == "You shipped the invoice and kept the report moving."
    # Stats are still computed from real data, not generated by the model.
    assert summary["stats"]["completed_in_period"] == 1 and summary["stats"]["active"] == 1
    assert summary["facts"]["completed_titles"] == ["Send the invoice"]

    # With AI disabled the same request uses the rules summary.
    rules = (await client.get(f"{API}/analytics/summary", params={"period": "week", "ai": False})).json()
    assert rules["used_ai"] is False and rules["provider"] == "rules" and rules["title"] != "A steady week"
    assert calls.count("SummaryContent") == 1


async def test_ai_failure_falls_back_to_rules_with_honest_flags(client, user, fake_health, monkeypatch):
    """If the model errors, every flow still completes through deterministic logic with used_ai=False."""
    from app.llm_providers.base import ProviderError
    from app.llm_providers.providers import ChatModelProvider

    await client.put(f"{API}/ai/providers/ollama", json={"enabled": True})

    async def fake_complete(self, messages, *, schema=None, temperature=None, max_tokens=None, timeout=None):
        raise ProviderError("model is not loaded", kind="server", retryable=False, provider="ollama", status_code=500)

    monkeypatch.setattr(ChatModelProvider, "complete", fake_complete)

    cap = await client.post(f"{API}/assistant/capture", json={"text": "Call the dentist tomorrow at 10am"})
    assert cap.status_code == 200, cap.text
    body = cap.json()
    assert body["used_ai"] is False and body["provider"] == "rules"
    assert [t["title"] for t in body["created"]] == ["Call the dentist"]
    assert body["created"][0]["category"]["slug"] == "health"
    assert body["notes"], "the user is told why AI was not used"

    jd = await client.post(
        f"{API}/jobs/parse-jd",
        json={"text": "Job Title: Data Engineer\nCompany: Globex\nLocation: NYC\n\nWe need Python, SQL and Airflow experience for our data platform team.\n"},
    )
    assert jd.status_code == 200, jd.text
    jbody = jd.json()
    assert jbody["used_ai"] is False and jbody["provider"] == "rules"
    assert jbody["company"] == "Globex" and jbody["role"] == "Data Engineer"
    # Capture already failed three LLM rounds (extract, classify, priority), so the breaker is open now.
    assert jbody["errors"] and jbody["errors"][0]["provider"] == "ollama"
    assert jbody["errors"][0]["kind"] == "circuit_open"
    usage = (await client.get(f"{API}/ai/usage")).json()
    assert usage["circuit_states"]["ollama"]["state"] == "open"
    assert usage["successful_calls"] == 0
