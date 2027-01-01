"""Metadata by default. Content inspection requires explicit opt-in."""
import asyncio
import base64
import json
import logging
import re
import uuid
from contextlib import contextmanager
from functools import wraps

import httpx
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.core.config import settings

log = logging.getLogger("taskpilot.trace")
provider = TracerProvider(resource=Resource({"service.name": "taskpilot"}))


def configure_langfuse():
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    host = (settings.langfuse_host or "https://cloud.langfuse.com").rstrip("/")
    keys = f"{settings.langfuse_public_key}:{settings.langfuse_secret_key}"
    token = base64.b64encode(keys.encode()).decode()
    exporter = OTLPSpanExporter(endpoint=host + "/api/public/otel/v1/traces",
                                headers={"Authorization": "Basic " + token}, timeout=5)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    return True


@contextmanager
def span(name, **attributes):
    tracer = provider.get_tracer("taskpilot")
    with tracer.start_as_current_span(name, attributes=attributes, record_exception=False,
                                      set_status_on_exception=False) as current:
        try:
            yield current
        except BaseException as exc:
            # LangGraph pauses by raising GraphInterrupt. This is expected control flow.
            if type(exc).__name__ != "GraphInterrupt":
                current.set_status(trace.StatusCode.ERROR)
                current.set_attribute("error.type", type(exc).__name__)
                log.warning("trace=%032x span=%s error=%s", current.get_span_context().trace_id,
                            name, type(exc).__name__)
            raise


def traced(name):
    def decorate(func):
        @wraps(func)
        async def run(*args, **kwargs):
            with span(name):
                return await func(*args, **kwargs)
        return run
    return decorate

_pending: set[asyncio.Task] = set()


async def _post_score(payload):
    host = (settings.langfuse_host or "https://cloud.langfuse.com").rstrip("/")
    auth = (settings.langfuse_public_key, settings.langfuse_secret_key)
    try:
        async with httpx.AsyncClient(auth=auth, timeout=5) as client:
            response = await client.post(host + "/api/public/scores", json=payload)
            response.raise_for_status()
    except Exception as exc:
        log.warning("Score export failed: %s", type(exc).__name__)


def score(name, value):
    """Associate a numeric measurement with the active observation without blocking it."""
    current = trace.get_current_span()
    if not current.is_recording() or not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return
    if len(_pending) >= 64:
        log.warning("Score queue full")
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    ctx = current.get_span_context()
    payload = dict(id=str(uuid.uuid4()), traceId=f"{ctx.trace_id:032x}",
                   observationId=f"{ctx.span_id:016x}", name=name,
                   value=float(value), dataType="NUMERIC")
    task = loop.create_task(_post_score(payload))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def flush_langfuse():
    if _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)
    await asyncio.to_thread(provider.force_flush, 5000)


_PRIVATE = re.compile(
    r"(?i)[\w.+-]+@[\w.-]+|(?:\+?\d[ ().-]*){10,15}|"
    r"(?:sk-|nvapi-|ghp_|ya29\.)[\w.-]+|bearer\s+[^\s\x22]+|"
    r"(?:api[_-]?key|password|secret|access_token|refresh_token)[\x22' ]*[:=][\x22' ]*[^\s\x22,]+"
)


def _preview(text, key):
    if not isinstance(text, str):
        return "[unavailable]"
    if key:
        text = text.replace(key, "[redacted]")
    clean = _PRIVATE.sub("[redacted]", text)
    return clean[:16000] + (" [truncated]" if len(clean) > 16000 else "")


@contextmanager
def generation(cfg, messages, **attributes):
    prefix = "langfuse.observation."
    with span("model.call", provider=cfg.provider, **attributes) as call:
        call.set_attribute(prefix + "type", "generation")
        call.set_attribute(prefix + "model.name", cfg.model)
        call.set_attribute(prefix + "metadata.provider", cfg.provider)
        capture = settings.langfuse_capture_content and call.is_recording()
        if capture:
            inputs = [{"role": m.role, "content": _preview(m.content, cfg.api_key)} for m in messages[-32:]]
            call.set_attribute(prefix + "input", json.dumps(inputs, ensure_ascii=False))

        def record(result):
            model = result.model or cfg.model
            call.set_attribute(prefix + "model.name", model)
            inp, out = result.prompt_tokens or 0, result.completion_tokens or 0
            call.set_attribute("input_tokens", inp)
            call.set_attribute("output_tokens", out)
            if inp + out:
                usage = dict(input=inp, output=out, total=inp + out)
                call.set_attribute(prefix + "usage_details", json.dumps(usage))
                costs = settings.token_cost(cfg.provider, model, inp, out)
                if costs is not None:
                    call.set_attribute(prefix + "cost_details", json.dumps(costs))
            if capture:
                content = result.text
                if not content and result.parsed is not None:
                    parsed = result.parsed
                    content = parsed.model_dump_json() if hasattr(parsed, "model_dump_json") else json.dumps(parsed, default=str)
                output = dict(role="assistant", content=_preview(content or "", cfg.api_key))
                call.set_attribute(prefix + "output", json.dumps(output, ensure_ascii=False))

        try:
            def safe_record(result):
                try:
                    record(result)
                except Exception as exc:
                    log.warning("Generation metadata skipped: %s", type(exc).__name__)

            yield safe_record
        except Exception:
            score("model_success", 0)
            raise
        else:
            score("model_success", 1)
