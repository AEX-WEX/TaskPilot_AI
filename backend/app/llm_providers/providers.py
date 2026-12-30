"""LangChain-backed provider adapters (Ollama + OpenAI-compatible + Anthropic + Gemini)."""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.llm_providers.base import (
    BaseLLMProvider,
    HealthResult,
    LLMMessage,
    LLMResult,
    ProviderError,
    RuntimeConfig,
)

ANTHROPIC_VERSION = "2023-06-01"


def _text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                if block.get("type") in (None, "text") and isinstance(block.get("text"), str):
                    parts.append(block["text"])
        return "\n".join(parts).strip()
    return str(content)


def _extract_json(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        return text
    start = min(starts)
    end = max(text.rfind("}"), text.rfind("]"))
    if end <= start:
        return text[start:]
    return text[start : end + 1]


def _usage_of(raw: Any) -> tuple[int, int]:
    usage = getattr(raw, "usage_metadata", None) or {}
    if not isinstance(usage, dict):
        usage = {}
    prompt = usage.get("input_tokens") or usage.get("prompt_tokens") or 0
    completion = usage.get("output_tokens") or usage.get("completion_tokens") or 0
    response_meta = getattr(raw, "response_metadata", None) or {}
    if not prompt and isinstance(response_meta, dict):
        prompt = response_meta.get("prompt_eval_count") or 0
    if not completion and isinstance(response_meta, dict):
        completion = response_meta.get("eval_count") or 0
    return int(prompt or 0), int(completion or 0)


def classify_exception(exc: BaseException, provider: str) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
        return ProviderError("The provider timed out.", kind="timeout", retryable=True, provider=provider)
    name = type(exc).__name__.lower()
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    msg = str(exc)[:400] or type(exc).__name__
    if status in (401, 403) or "authentication" in name or "permissiondenied" in name or "unauthorized" in msg.lower():
        return ProviderError(f"Authentication failed: {msg}", kind="auth", retryable=False, provider=provider, status_code=status)
    if status == 404 or "notfound" in name or "model_not_found" in msg.lower() or "does not exist" in msg.lower():
        return ProviderError(f"Model or endpoint not found: {msg}", kind="model_missing", retryable=False, provider=provider, status_code=status)
    if status == 429 or "ratelimit" in name or "resourceexhausted" in name or "rate limit" in msg.lower():
        return ProviderError(f"Rate limited: {msg}", kind="rate_limit", retryable=True, provider=provider, status_code=status)
    if isinstance(exc, ValidationError) or "parsing" in name or "outputparser" in name:
        return ProviderError(f"Model output failed validation: {msg}", kind="validation", retryable=False, provider=provider)
    if status is not None and 500 <= int(status) <= 599 or "internalserver" in name or "serviceunavailable" in name or "overloaded" in msg.lower():
        return ProviderError(f"Provider server error: {msg}", kind="server", retryable=True, provider=provider, status_code=status)
    if status in (400, 422) or "badrequest" in name or "invalidargument" in name or "failedvalidation" in name:
        return ProviderError(f"Invalid request: {msg}", kind="invalid_request", retryable=False, provider=provider, status_code=status)
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, ConnectionError, OSError)) or "connection" in name or "connect" in name or "apiconnection" in name:
        return ProviderError(f"Could not reach the provider: {msg}", kind="connection", retryable=True, provider=provider)
    if "timeout" in name or "timed out" in msg.lower():
        return ProviderError("The provider timed out.", kind="timeout", retryable=True, provider=provider)
    return ProviderError(f"Provider error: {msg}", kind="unknown", retryable=True, provider=provider, status_code=status)


def model_available(model: str | None, models: list[str]) -> bool:
    if not model or not models:
        return True
    if model in models:
        return True
    if ":" not in model:
        return any(m.split(":")[0] == model for m in models)
    return False


class ChatModelProvider(BaseLLMProvider):
    """Uses LangChain chat models for all inference and structured output parsing."""

    def __init__(self, cfg: RuntimeConfig) -> None:
        super().__init__(cfg)
        self.name = cfg.provider

    # ------------------------------------------------------------------ model builders
    def _build_model(self, *, temperature: float, max_tokens: int, timeout: float):
        cfg = self.cfg
        if cfg.provider == "ollama":
            from langchain_ollama import ChatOllama

            kwargs: dict[str, Any] = dict(
                model=cfg.model,
                base_url=cfg.base_url or "http://127.0.0.1:11434",
                temperature=temperature,
                num_predict=max_tokens,
                num_ctx=settings.ollama_num_ctx,
                validate_model_on_init=False,
                client_kwargs={"timeout": timeout},
            )
            try:
                return ChatOllama(**kwargs, reasoning=False)
            except Exception:
                return ChatOllama(**kwargs)

        if cfg.provider in {"openai", "groq", "openrouter", "nvidia", "custom"}:
            from langchain_openai import ChatOpenAI

            if not cfg.model:
                raise ProviderError("No model configured.", kind="invalid_request", retryable=False, provider=cfg.provider)
            base_url = (cfg.base_url or "").rstrip("/") or None
            headers: dict[str, str] = {}
            if cfg.provider == "openrouter":
                headers = {"HTTP-Referer": "http://localhost:3000", "X-Title": "TaskPilot AI"}
            if cfg.provider == "nvidia":
                # Its models think before answering and that counts towards the limit, so leave room for the answer.
                max_tokens = max(max_tokens, 4096)
            return ChatOpenAI(
                model=cfg.model,
                api_key=cfg.api_key or "not-needed",
                base_url=base_url,
                temperature=temperature,
                timeout=timeout,
                max_retries=0,
                max_tokens=max_tokens,
                default_headers=headers or None,
            )

        if cfg.provider == "anthropic":
            from langchain_anthropic import ChatAnthropic

            if not cfg.api_key:
                raise ProviderError("Anthropic API key is missing.", kind="auth", retryable=False, provider="anthropic")
            return ChatAnthropic(
                model=cfg.model,
                api_key=cfg.api_key,
                temperature=temperature,
                timeout=timeout,
                max_retries=0,
                max_tokens=max_tokens,
            )

        if cfg.provider == "gemini":
            from langchain_google_genai import ChatGoogleGenerativeAI

            if not cfg.api_key:
                raise ProviderError("Gemini API key is missing.", kind="auth", retryable=False, provider="gemini")
            return ChatGoogleGenerativeAI(
                model=cfg.model,
                google_api_key=cfg.api_key,
                temperature=temperature,
                timeout=timeout,
                max_retries=0,
                max_output_tokens=max_tokens,
            )

        raise ProviderError(f"Unsupported provider '{cfg.provider}'.", kind="invalid_request", provider=cfg.provider)

    # ------------------------------------------------------------------ inference
    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        schema: type[BaseModel] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
    ) -> LLMResult:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

        cfg = self.cfg
        started = time.perf_counter()
        temp = cfg.temperature if temperature is None else temperature
        max_tok = int(max_tokens or cfg.max_tokens)
        call_timeout = float(timeout or cfg.timeout_seconds)

        lc_messages = []
        for m in messages:
            if m.role == "system":
                lc_messages.append(SystemMessage(content=m.content))
            elif m.role == "assistant":
                lc_messages.append(AIMessage(content=m.content))
            else:
                lc_messages.append(HumanMessage(content=m.content))

        try:
            model = self._build_model(temperature=temp, max_tokens=max_tok, timeout=call_timeout)
            if schema is not None:
                parsed, raw, used_schema = await asyncio.wait_for(
                    self._run_structured(model, lc_messages, schema, max_tok, temp, call_timeout),
                    timeout=call_timeout + 5,
                )
                text = _text_of(getattr(raw, "content", "")) if raw is not None else ""
                if used_schema == "repair" and not text:
                    text = json.dumps(parsed, default=str) if hasattr(parsed, "model_dump") else ""
                prompt_tok, completion_tok = _usage_of(raw)
                return LLMResult(
                    text=text, parsed=parsed, provider=cfg.provider, model=cfg.model,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    prompt_tokens=prompt_tok, completion_tokens=completion_tok,
                )
            raw = await asyncio.wait_for(model.ainvoke(lc_messages), timeout=call_timeout + 5)
            text = _text_of(getattr(raw, "content", raw))
            prompt_tok, completion_tok = _usage_of(raw)
            return LLMResult(
                text=text, provider=cfg.provider, model=cfg.model,
                latency_ms=int((time.perf_counter() - started) * 1000),
                prompt_tokens=prompt_tok, completion_tokens=completion_tok,
            )
        except Exception as exc:  # noqa: BLE001
            raise classify_exception(exc, cfg.provider) from exc

    async def _run_structured(self, model, lc_messages, schema: type[BaseModel], max_tok: int, temp: float, timeout: float):
        kwargs: dict[str, Any] = {"include_raw": True}
        if self.cfg.provider == "ollama":
            kwargs["method"] = "json_schema"
        try:
            structured = model.with_structured_output(schema, **kwargs)
        except TypeError:
            kwargs.pop("method", None)
            structured = model.with_structured_output(schema, **kwargs)
        result = await structured.ainvoke(lc_messages)
        parsed = None
        raw = None
        error: Any = None
        if isinstance(result, dict):
            parsed = result.get("parsed")
            raw = result.get("raw")
            error = result.get("parsing_error")
        elif isinstance(result, BaseModel):
            parsed = result
        elif isinstance(result, schema):
            parsed = result
        elif isinstance(result, dict):
            try:
                parsed = schema.model_validate(result)
            except ValidationError as exc:
                error = exc

        if isinstance(parsed, schema):
            return parsed, raw, "structured"
        if isinstance(parsed, dict):
            try:
                return schema.model_validate(parsed), raw, "structured"
            except ValidationError as exc:
                error = exc

        # One bounded repair attempt: show the model what it produced and ask for clean JSON.
        raw_text = _text_of(getattr(raw, "content", "")) if raw is not None else ""
        repair_messages = list(lc_messages)
        if raw_text:
            repair_messages.append(AIMessage(content=raw_text[:6000]))
        repair_messages.append(
            HumanMessage(
                content=(
                    "Your previous reply could not be validated against the required schema "
                    f"({str(error)[:500] if error else 'invalid output'}). "
                    "Reply again with ONLY a valid JSON object matching the schema. No markdown, no commentary."
                )
            )
        )
        raw2 = await asyncio.wait_for(model.ainvoke(repair_messages), timeout=timeout + 5)
        text2 = _text_of(getattr(raw2, "content", raw2))
        try:
            parsed2 = schema.model_validate_json(_extract_json(text2))
            return parsed2, raw2, "repair"
        except ValidationError as exc:
            raise ProviderError(
                f"Structured output validation failed after one repair attempt: {str(exc)[:300]}",
                kind="validation", retryable=False, provider=self.cfg.provider,
            ) from exc

    # ------------------------------------------------------------------ health & models
    def _cloud_ready_error(self) -> HealthResult | None:
        info_requires_key = self.cfg.provider in {"openai", "gemini", "anthropic", "groq", "openrouter", "nvidia"}
        if info_requires_key and not self.cfg.api_key:
            return HealthResult(ok=False, status="unconfigured", detail="Add an API key to use this provider.")
        if self.cfg.provider == "custom" and not self.cfg.base_url:
            return HealthResult(ok=False, status="unconfigured", detail="Set the base URL of your OpenAI-compatible endpoint.")
        return None

    async def health(self) -> HealthResult:
        started = time.perf_counter()
        cfg = self.cfg
        timeout = httpx.Timeout(6.0, connect=3.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                if cfg.provider == "ollama":
                    base = (cfg.base_url or "http://127.0.0.1:11434").rstrip("/")
                    resp = await client.get(f"{base}/api/tags")
                    latency = int((time.perf_counter() - started) * 1000)
                    if resp.status_code != 200:
                        return HealthResult(False, "unavailable", f"Ollama returned HTTP {resp.status_code}.", latency)
                    data = resp.json()
                    models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                    if not models:
                        return HealthResult(False, "model_missing", "Ollama is running but has no models. Run `ollama pull qwen3:4b`.", latency, models)
                    if not model_available(cfg.model, models):
                        return HealthResult(False, "model_missing", f"Ollama is running, but '{cfg.model}' is not pulled. Run `ollama pull {cfg.model}`.", latency, models)
                    return HealthResult(True, "healthy", f"Ollama reachable · {len(models)} model(s) available.", latency, models)

                ready_err = self._cloud_ready_error()
                if ready_err:
                    return ready_err

                if cfg.provider in {"openai", "groq", "openrouter", "nvidia", "custom"}:
                    base = (cfg.base_url or "").rstrip("/")
                    headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
                    resp = await client.get(f"{base}/models", headers=headers)
                    latency = int((time.perf_counter() - started) * 1000)
                    if resp.status_code == 200:
                        try:
                            models = [m.get("id", "") for m in resp.json().get("data", []) if m.get("id")]
                        except Exception:
                            models = []
                        if models and not model_available(cfg.model, models):
                            return HealthResult(False, "model_missing", f"'{cfg.model}' is not in this endpoint's model list.", latency, models)
                        return HealthResult(True, "healthy", f"Endpoint reachable · {len(models)} model(s)." if models else "Endpoint reachable.", latency, models)
                    if resp.status_code in (401, 403):
                        return HealthResult(False, "auth_error", "The API key was rejected.", latency)
                    if resp.status_code == 404:
                        return HealthResult(True, "degraded", "Endpoint reachable, but /models is not available to verify the key.", latency)
                    if resp.status_code == 429:
                        return HealthResult(False, "degraded", "Rate limited by the provider right now.", latency)
                    return HealthResult(False, "unavailable", f"Endpoint returned HTTP {resp.status_code}.", latency)

                if cfg.provider == "anthropic":
                    base = (cfg.base_url or "https://api.anthropic.com").rstrip("/")
                    resp = await client.get(
                        f"{base}/v1/models?limit=100",
                        headers={"x-api-key": cfg.api_key, "anthropic-version": ANTHROPIC_VERSION},
                    )
                    latency = int((time.perf_counter() - started) * 1000)
                    if resp.status_code == 200:
                        models = [m.get("id", "") for m in resp.json().get("data", []) if m.get("id")]
                        if models and not model_available(cfg.model, models):
                            return HealthResult(False, "model_missing", f"'{cfg.model}' is not available for this key.", latency, models)
                        return HealthResult(True, "healthy", f"Anthropic reachable · {len(models)} model(s).", latency, models)
                    if resp.status_code in (401, 403):
                        return HealthResult(False, "auth_error", "The API key was rejected.", latency)
                    return HealthResult(False, "unavailable", f"Anthropic returned HTTP {resp.status_code}.", latency)

                if cfg.provider == "gemini":
                    resp = await client.get(
                        "https://generativelanguage.googleapis.com/v1beta/models",
                        params={"key": cfg.api_key, "pageSize": 100},
                    )
                    latency = int((time.perf_counter() - started) * 1000)
                    if resp.status_code == 200:
                        models = [
                            str(m.get("name", "")).removeprefix("models/")
                            for m in resp.json().get("models", [])
                            if m.get("name")
                        ]
                        if models and not model_available(cfg.model, models):
                            return HealthResult(False, "model_missing", f"'{cfg.model}' is not available for this key.", latency, models)
                        return HealthResult(True, "healthy", f"Gemini reachable · {len(models)} model(s).", latency, models)
                    if resp.status_code in (400, 401, 403):
                        return HealthResult(False, "auth_error", "The API key was rejected.", latency)
                    return HealthResult(False, "unavailable", f"Gemini returned HTTP {resp.status_code}.", latency)
        except httpx.TimeoutException:
            return HealthResult(False, "unavailable", "Connection timed out.", int((time.perf_counter() - started) * 1000))
        except Exception as exc:  # noqa: BLE001
            return HealthResult(False, "unavailable", f"Could not reach provider: {str(exc)[:200]}", int((time.perf_counter() - started) * 1000))
        return HealthResult(False, "unavailable", "Unknown provider.")

    async def list_models(self) -> list[str]:
        return (await self.health()).models
