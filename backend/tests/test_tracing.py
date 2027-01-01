import json

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core import tracing
from app.llm_providers.base import LLMMessage, LLMResult, RuntimeConfig


@pytest.mark.asyncio
async def test_generation_analytics(monkeypatch):
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "provider", provider)
    scores = []

    async def collect(payload):
        scores.append(payload)

    monkeypatch.setattr(tracing, "_post_score", collect)
    settings = tracing.settings
    monkeypatch.setattr(settings, "langfuse_public_key", "test")
    monkeypatch.setattr(settings, "langfuse_secret_key", "secret")
    monkeypatch.setattr(settings, "ai_token_prices", {"nvidia:demo": (1, 2)})
    monkeypatch.setattr(settings, "langfuse_capture_content", True)
    cfg = RuntimeConfig("nvidia", "demo", api_key="private-key")
    messages = [LLMMessage("user", "Email test@example.org private-key")]
    with tracing.generation(cfg, messages) as record:
        record(LLMResult(parsed={"answer": "Ready", "password": "hidden"}, prompt_tokens=10, completion_tokens=5))
    with pytest.raises(ValueError):
        with tracing.generation(cfg, messages):
            raise ValueError("sensitive failure")
    await tracing.flush_langfuse()
    success, failure = exporter.get_finished_spans()
    attrs = success.attributes
    assert attrs["langfuse.observation.type"] == "generation"
    assert attrs["langfuse.observation.model.name"] == "demo"
    assert json.loads(attrs["langfuse.observation.usage_details"]) == {"input": 10, "output": 5, "total": 15}
    assert json.loads(attrs["langfuse.observation.cost_details"])["total"] == pytest.approx(0.00002)
    assert "Email" in attrs["langfuse.observation.input"]
    assert "Ready" in attrs["langfuse.observation.output"]
    assert all(secret not in success.to_json() for secret in ["test@example.org", "private-key", "hidden"])
    assert "sensitive failure" not in failure.to_json()
    assert "langfuse.observation.usage_details" not in failure.attributes
    assert [(s["name"], s["value"]) for s in scores] == [("model_success", 1), ("model_success", 0)]
    for payload, span in zip(scores, [success, failure]):
        assert payload["traceId"] == f"{span.context.trace_id:032x}"
        assert payload["observationId"] == f"{span.context.span_id:016x}"


def test_unknown_cost_is_distinct_from_free(monkeypatch):
    settings = tracing.settings
    monkeypatch.setattr(settings, "ai_token_prices", {"nvidia:prototype": (0, 0)})
    assert settings.token_cost("nvidia", "prototype", 20, 10)["total"] == 0
    assert settings.token_cost("nvidia", "prototype", 0, 0) is None
    assert settings.token_cost("nvidia", "unknown", 20, 10) is None
