"""Chat panel support: attached tasks, stopping a reply, and no state leaking between turns."""
from __future__ import annotations

import asyncio

from app.llm_providers.providers import ChatModelProvider
from app.services import assistant as assistant_service
from tests.conftest import API, _make_client, signup


async def _task(client, title: str, **extra) -> str:
    return (await client.post(f"{API}/tasks", json={"title": title, **extra})).json()["id"]


async def _conversation(client) -> str:
    return (await client.post(f"{API}/assistant/conversations", json={})).json()["id"]


async def _say(client, cid: str, content: str, **extra):
    return await client.post(f"{API}/assistant/conversations/{cid}/messages", json={"content": content, **extra})


async def _titles(client) -> set[str]:
    return {t["title"] for t in (await client.get(f"{API}/tasks")).json()["items"]}


async def test_plan_covers_only_the_attached_tasks(client, user):
    picked = [await _task(client, "Paint the fence", priority=3), await _task(client, "Fix the gate", priority=2)]
    await _task(client, "Unrelated urgent thing", priority=0)
    before = await _titles(client)
    res = (await _say(client, await _conversation(client), "Plan these 2 tasks", task_ids=picked)).json()
    assert {a["task_id"] for a in res["pending_approval"]["actions"]} == set(picked)
    assert "Unrelated" not in str(res)
    assert {a["label"] for a in res["pending_approval"]["actions"]} == {"Paint the fence", "Fix the gate"}
    assert {t["title"] for t in res["messages"][0]["meta"]["attached_tasks"]} == {"Paint the fence", "Fix the gate"}
    assert await _titles(client) == before


async def test_attached_message_is_never_captured_as_a_task_and_scope_ends_with_it(client, user):
    picked = await _task(client, "Paint the fence")
    await _task(client, "Fix the gate")
    before = await _titles(client)
    cid = await _conversation(client)
    assert (await _say(client, cid, "Give me tips for getting this done", task_ids=[picked])).status_code == 200
    assert await _titles(client) == before
    scoped = (await _say(client, cid, "How many tasks do I have?", task_ids=[picked])).json()["messages"][1]["content"]
    everything = (await _say(client, cid, "How many tasks do I have?")).json()["messages"][1]["content"]
    assert "1 active task" in scoped and "2 active tasks" in everything


async def test_other_users_tasks_cannot_be_attached(client, user):
    mine = await _task(client, "Private")
    async with _make_client() as other:
        await signup(other, email="other@example.com")
        res = await _say(other, await _conversation(other), "Plan these", task_ids=[mine])
        assert res.status_code == 400 and res.json()["error"]["code"] == "tasks_missing"


async def test_notes_from_one_reply_do_not_appear_on_the_next(client, user):
    cid = await _conversation(client)
    first = (await _say(client, cid, "Tell me something nice?")).json()
    assert any("AI unavailable" in n for n in first["meta"]["notes"])
    second = (await _say(client, cid, "Hello")).json()
    assert second["meta"]["notes"] == []


async def test_stop_cancels_the_model_and_the_conversation_stays_usable(client, monkeypatch):
    info = await signup(client, rules_only=False)
    assert info["user"]
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def slow(self, *args, **kwargs):
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(ChatModelProvider, "complete", slow)
    cid = await _conversation(client)
    assert (await client.post(f"{API}/assistant/conversations/{cid}/stop")).json() == {"stopped": False}
    sending = asyncio.create_task(_say(client, cid, "Tell me something nice?"))
    await asyncio.wait_for(started.wait(), 10)
    assert (await _say(client, cid, "Another one")).status_code == 409
    async with _make_client() as other:
        await signup(other, email="other@example.com")
        assert (await other.post(f"{API}/assistant/conversations/{cid}/stop")).status_code == 404
    assert (await client.post(f"{API}/assistant/conversations/{cid}/stop")).json() == {"stopped": True}
    res = await asyncio.wait_for(sending, 10)
    assert res.status_code == 200 and "Stopped" in res.json()["messages"][1]["content"]
    assert cancelled.is_set() and assistant_service._runs == {}
    assert (await _say(client, cid, "Hello")).status_code == 200
