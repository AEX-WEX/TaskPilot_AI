"""Run from backend with .venv/Scripts/python.exe evaluate_ai.py. Use --nvidia to run synthetic cases with the configured cloud model."""
import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import asyncio
from sqlalchemy import select
from app.core.db import SessionLocal, engine
from app.models.user import AISetting, ProviderConfig
from app.llm_providers.providers import ChatModelProvider
from app.llm_providers.router import router, _normalize_messages
from app.llm_providers.base import ProviderError
from app.core.tracing import span
from app.agents.schemas import TaskExtraction, EmailDraftContent
from app.models.task import Category
from app.agents import prompts
from app.agents.application_email import NUMBER, application_body, evidence, supported
from app.agents.deterministic import extract_tasks_deterministic
from app.agents.pipeline import detect_intent

DATA = Path(__file__).with_name("evaluation_cases.json")
NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)


async def nvidia_predictions(cases):
    async with SessionLocal() as db:
        rows = (await db.execute(select(ProviderConfig, AISetting).join(
            AISetting, AISetting.user_id == ProviderConfig.user_id
        ).where(ProviderConfig.provider == "nvidia", ProviderConfig.enabled.is_(True),
                AISetting.cloud_consent.is_(True), AISetting.mode != "local_only"))).all()
        if len(rows) != 1:
            raise SystemExit("Expected one cloud-enabled NVIDIA account.")
        cfg = router._config_from("nvidia", *rows[0])
    await engine.dispose()
    if not cfg.api_key or cfg.base_url.rstrip("/") != "https://integrate.api.nvidia.com/v1":
        raise SystemExit("Check NVIDIA credentials and endpoint.")
    provider = ChatModelProvider(cfg)
    slots = asyncio.Semaphore(2)

    async def infer(messages, schema):
        async with slots:
            try:
                with span("evaluation.call", provider="nvidia", schema=schema.__name__):
                    response = await provider.complete(_normalize_messages(messages), schema=schema,
                                                       temperature=0, timeout=90)
                    if response.provider != "nvidia" or response.model != cfg.model:
                        raise SystemExit("Unexpected provider or model.")
                    return schema.model_validate(response.parsed)
            except ProviderError as error:
                raise SystemExit(f"NVIDIA evaluation incomplete: {error.kind}") from None

    tasks = [infer(prompts.extraction_messages(text, NOW, "UTC"), TaskExtraction) for text, _ in cases["tasks"]]
    emails = []
    for example in cases["emails"]:
        facts = dict(company="Acme", sender_name="Alex", recruiter_name="Dana",
                     role=example["role"], resume_excerpt=example["resume"])
        facts["resume_highlights"] = evidence(example["resume"], example["role"])[:8]
        messages = prompts.email_messages(facts, "application", "professional", None, NOW, "UTC")
        emails.append(infer(messages, EmailDraftContent))
    results = await asyncio.gather(*tasks, *emails)
    return cfg.model, results[:len(tasks)], results[len(tasks):]


def evaluate(cases, task_results=None, email_results=None):
    categories = [Category(name="Other", slug="other", keywords=[], description="")]
    failures = []
    matched = predicted = expected = correct = 0
    for index, (text, labels) in enumerate(cases["tasks"]):
        if task_results is not None:
            drafts = task_results[index].model_dump()["tasks"]
        else:
            drafts = extract_tasks_deterministic(text, now=NOW, tz_name="UTC", categories=categories)
        actual = Counter(d["title"].casefold() for d in drafts)
        target = Counter(label.casefold() for label in labels)
        matched += sum((target & actual).values())
        predicted += len(drafts)
        expected += len(labels)
        if actual != target:
            failures.append({"task": text, "expected": labels, "actual": list(actual.elements())})
    for text, label in cases["intents"]:
        intent, _ = detect_intent(text)
        correct += int(intent == label)
        if intent != label:
            failures.append({"intent": text, "expected": label, "actual": intent})

    claims = unsupported = rejected = raw_claims = raw_unsupported = 0
    rejected_roles = []
    for index, example in enumerate(cases["emails"]):
        facts = {"resume_excerpt": example["resume"], "role": example["role"]}
        body = email_results[index].body if email_results is not None else application_body(facts)
        raw = NUMBER.findall(body)
        raw_claims += len(raw)
        raw_unsupported += sum(number not in example["metrics"] for number in raw)
        facts["resume_highlights"] = evidence(example["resume"], example["role"])[:8]
        if email_results is not None and not supported(body, facts):
            rejected += 1
            rejected_roles.append(example["role"])
            body = application_body(facts)
        numbers = NUMBER.findall(body)
        claims += len(numbers)
        extra = set(numbers) - set(example["metrics"])
        unsupported += sum(n in extra for n in numbers)
        if extra or set(example["metrics"]) - set(numbers):
            failures.append({"role": example["role"], "expected": example["metrics"], "actual": numbers})
    for resume, claim, expected_result in cases["checks"]:
        if supported(claim, {"resume_excerpt": resume}) != expected_result:
            failures.append({"claim": claim, "expected_support": expected_result})
    return {
        "task_precision": matched / predicted if predicted else 0,
        "task_recall": matched / expected,
        "intent_accuracy": correct / len(cases["intents"]),
        "raw_numeric_claims": raw_claims,
        "raw_unsupported_numbers": raw_unsupported,
        "rejected_drafts": rejected,
        "rejected_roles": rejected_roles,
        "numeric_claims": claims,
        "unsupported_numeric_claim_rate": unsupported / claims if claims else None,
        "failures": failures,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--simulate-regression", action="store_true", help="Inject one incorrect intent label in memory.")
    parser.add_argument("--nvidia", action="store_true", help="Evaluate NVIDIA extraction and email prompts. Routing uses rules.")
    args = parser.parse_args()
    data = DATA.read_bytes()
    cases = json.loads(data.decode("utf-8-sig"))
    if args.simulate_regression:
        cases["intents"][0][1] = "wrong"
    model, tasks, emails = asyncio.run(nvidia_predictions(cases)) if args.nvidia else ("offline rules", None, None)
    result = evaluate(cases, tasks, emails)
    result.update(dataset=hashlib.sha256(data).hexdigest()[:12], model=model, routing="rules",
                  prompt_version=hashlib.sha256(Path(prompts.__file__).read_bytes()).hexdigest()[:12],
                  simulated=args.simulate_regression)
    print(json.dumps(result, indent=2))
    raise SystemExit(int(bool(result["failures"])))
