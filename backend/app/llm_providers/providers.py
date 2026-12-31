"""LangChain-backed provider adapters (Ollama + OpenAI-compatible + Anthropic + Gemini).

One class, ``ChatModelProvider``, covers all vendors: it builds the right LangChain model, runs it,
validates structured output and tests the connection. The router (``router.py``) calls it for real work;
``services/ai_config.py`` calls it for the settings screen.
"""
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

# Version header that Anthropic's REST API requires. Only the health check calls that API directly.
ANTHROPIC_VERSION = "2023-06-01"


def _text_of(content: Any) -> str:
    """Plain text of a model reply. Some models return a list of blocks; only the text blocks are kept."""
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
    """Cut the JSON part out of a reply that may also have a code fence or extra text around it."""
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
    """Return (prompt tokens, completion tokens). Providers use different names; unknown counts are 0."""
    usage = getattr(raw, "usage_metadata", None) or {}
    if not isinstance(usage, dict):
        usage = {}
    prompt = usage.get("input_tokens") or usage.get("prompt_tokens") or 0
    completion = usage.get("output_tokens") or usage.get("completion_tokens") or 0
    response_meta = getattr(raw, "response_metadata", None) or {}
    # Ollama's own field names.
    if not prompt and isinstance(response_meta, dict):
        prompt = response_meta.get("prompt_eval_count") or 0
    if not completion and isinstance(response_meta, dict):
        completion = response_meta.get("eval_count") or 0
    return int(prompt or 0), int(completion or 0)


def classify_exception(exc: BaseException, provider: str) -> ProviderError:
    """Turn any exception into a ProviderError with a ``kind`` and a retry hint.

    Each vendor library has its own exception classes, so this looks at the status code, the class name and
    the message instead of importing them all. The order matters: the first match wins.
    """
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
        return ProviderError("The provider timed out.", kind="timeout", retryable=True, provider=provider)
    name = type(exc).__name__.lower()
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    msg = str(exc)[:400] or type(exc).__name__
    # Wrong key or missing model: a retry gives the same answer, so these are not retryable.
    if status in (401, 403) or "authentication" in name or "permissiondenied" in name or "unauthorized" in msg.lower():
        return ProviderError(f"Authentication failed: {msg}", kind="auth", retryable=False, provider=provider, status_code=status)
    if status == 404 or "notfound" in name or "model_not_found" in msg.lower() or "does not exist" in msg.lower():
        return ProviderError(f"Model or endpoint not found: {msg}", kind="model_missing", retryable=False, provider=provider, status_code=status)
    # Temporary problems (rate limit, server error, connection) are worth another try.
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
    """True when the model is in the provider's list. An empty list means we cannot tell, so assume yes."""
    if not model or not models:
        return True
    if model in models:
        return True
    # Ollama lists names with a tag ("llama3:latest"), so a name without a tag matches any tag.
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
        """Create the LangChain client for the configured provider. Raises ProviderError if a key or model is missing.

        Each library is imported only when needed. ``max_retries=0`` everywhere: the router does the retries,
        and retries inside the library would break its time budget.
        """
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
            # Switch off the model's thinking step for faster answers. The second call covers a version that
            # rejects the option.
            try:
                return ChatOllama(**kwargs, reasoning=False)
            except Exception:
                return ChatOllama(**kwargs)

        # These all speak the OpenAI API and differ only in base URL and key.
        if cfg.provider in {"openai", "groq", "openrouter", "nvidia", "custom"}:
            from langchain_openai import ChatOpenAI

            if not cfg.model:
                raise ProviderError("No model configured.", kind="invalid_request", retryable=False, provider=cfg.provider)
            base_url = (cfg.base_url or "").rstrip("/") or None
            headers: dict[str, str] = {}
            # OpenRouter uses these headers to identify the calling app.
            if cfg.provider == "openrouter":
                headers = {"HTTP-Referer": "http://localhost:3000", "X-Title": "TaskPilot AI"}
            if cfg.provider == "nvidia":
                # Its models think before answering and that counts towards the limit, so leave room for the answer.
                max_tokens = max(max_tokens, 4096)
            return ChatOpenAI(
                model=cfg.model,
                # The client needs some value, but a local OpenAI-compatible server may not use a key.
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
        """Call the model once and return its answer; with ``schema`` the answer is validated JSON.

        Every failure is raised as ProviderError, so the router only has one error type to handle.
        """
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

        cfg = self.cfg
        started = time.perf_counter()
        temp = cfg.temperature if temperature is None else temperature
        max_tok = int(max_tokens or cfg.max_tokens)
        call_timeout = float(timeout or cfg.timeout_seconds)

        # Convert our simple messages into LangChain's classes.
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
                # The library has its own timeout. This outer one, 5 seconds longer, is a safety net if it hangs.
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
        """Ask for output that matches ``schema``. Returns (parsed, raw message, "structured" or "repair").

        The design: if the first answer does not validate, ask the model once more, then raise a validation error.
        """
        kwargs: dict[str, Any] = {"include_raw": True}
        if self.cfg.provider == "ollama":
            kwargs["method"] = "json_schema"
        try:
            # include_raw keeps the original reply, needed for token counts and for the repair step.
            structured = model.with_structured_output(schema, **kwargs)
        except TypeError:
            kwargs.pop("method", None)
            structured = model.with_structured_output(schema, **kwargs)
        result = await structured.ainvoke(lc_messages)
        parsed = None
        raw = None
        error: Any = None
        # With include_raw the result is a dict with parsed, raw and parsing_error.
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
        """Report a missing key or base URL before making a network call. None means ready to test."""
        info_requires_key = self.cfg.provider in {"openai", "gemini", "anthropic", "groq", "openrouter", "nvidia"}
        if info_requires_key and not self.cfg.api_key:
            return HealthResult(ok=False, status="unconfigured", detail="Add an API key to use this provider.")
        if self.cfg.provider == "custom" and not self.cfg.base_url:
            return HealthResult(ok=False, status="unconfigured", detail="Set the base URL of your OpenAI-compatible endpoint.")
        return None

    async def health(self) -> HealthResult:
        """Test the provider without running the model: list its models and look for the chosen one.

        This costs no tokens. It never raises; problems are returned as a status and a readable detail.
        """
        started = time.perf_counter()
        cfg = self.cfg
        # Short timeouts, because the settings screen waits for this.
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
                        # Some compatible servers have no model list. The server answered, so count it as usable.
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
                    # Gemini answers 400 for an invalid key, so it is treated as a key problem here.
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
