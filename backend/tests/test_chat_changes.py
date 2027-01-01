"""Chat proposes creating, editing and deleting tasks, and nothing happens until it is approved.

Most tests use the ``model`` fixture, which returns prepared answers instead of calling an AI. They check
what the app does with such an answer: ids and links it cannot verify are dropped, and only approved
actions run. ``POST`` and ``model`` are also used by ``test_links.py``.
"""
from __future__ import annotations

import pytest

from app.agents.pipeline import detect_intent
from app.agents.schemas import ChangeRequest, ExtractedTaskDraft, PlanAction, TaskExtraction
from app.llm_providers.base import LLMResult
from app.llm_providers.providers import ChatModelProvider
from tests.conftest import API, signup

# A long pasted job post with one link and the user's own request at the end.
POST = """We're Hiring: Forward Deployed Engineer (FDE) | Remote | Budget: Up to 1+Cr

We're looking for someone who enjoys working closely with customers and turning real-world problems into AI-powered solutions.

What you'll do:

Talk to the customer, understand their problem, design an AI solution, build or connect it, fix technical issues, launch it successfully, and explain the results to both engineers and executives.

This role is a combination of:

Customer Success
Solutions Architecture
Software Integration
AI Implementation
Technical Consulting

Apply here: https://example.com/form
(Please fill out the Google Form. It will help us understand your profile better.)

Create a task , basically it's important FDE role , have to fill the google form"""


async def _titles(client) -> list[str]:
    """Titles of the open tasks, sorted."""
    return sorted(t["title"] for t in (await client.get(f"{API}/tasks")).json()["items"])


async def _chat(client, content: str, cid: str | None = None, **extra) -> dict:
    """Send a message (in a new conversation unless ``cid`` is given) and return the reply body."""
    cid = cid or (await client.post(f"{API}/assistant/conversations", json={})).json()["id"]
    res = await client.post(f"{API}/assistant/conversations/{cid}/messages", json={"content": content, **extra})
    assert res.status_code == 200, res.text
    return res.json()


async def _decide(client, body: dict, **decision) -> dict:
    """Approve or reject the proposal in ``body``. ``edits={"remove": [i]}`` skips single actions."""
    res = await client.post(f"{API}/assistant/conversations/{body['conversation_id']}/resume", json=decision)
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture
def model(monkeypatch):
    """A fake model: set ``replies`` to what it returns; ``prompts`` records what it was sent."""

    class Fake:
        replies: list = []
        prompts: list[str] = []

    fake = Fake()
    # A list of its own, so prompts are not shared between tests through the class.
    fake.prompts = []

    async def complete(self, messages, *, schema=None, **kwargs):
        fake.prompts.append("\n".join(m.content for m in messages))
        # Replies are used in order. An exception in the list is raised, to act like a failing provider.
        reply = fake.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(parsed=reply, provider="ollama", model="fake")

    monkeypatch.setattr(ChatModelProvider, "complete", complete)
    return fake


async def test_pasted_post_becomes_one_proposal_without_ai(client, user):
    body = await _chat(client, POST)
    actions = body["pending_approval"]["actions"]
    assert len(actions) == 1 and "https://example.com/form" in actions[0]["description"]
    assert await _titles(client) == []
    await _decide(client, body, approved=True)
    assert len(await _titles(client)) == 1
    task = (await client.get(f"{API}/tasks")).json()["items"][0]
    assert task["description"] == task["ai_meta"]["original_text"] == POST
    assert task["link"] == "https://example.com/form"


async def test_pasted_post_is_summarised_with_its_link(client, model):
    await signup(client, rules_only=False)
    model.replies = [ChangeRequest(reply="One task.", actions=[
        PlanAction(type="create_task", title="Fill in the form", description="- Remote FDE role", link="example.com/form"),
    ])]
    body = await _chat(client, POST)
    shown = body["pending_approval"]["actions"][0]
    assert (shown["description"], shown["link"]) == ("- Remote FDE role", "https://example.com/form")
    await _decide(client, body, approved=True)
    task = (await client.get(f"{API}/tasks")).json()["items"][0]
    assert (task["description"], task["link"]) == ("- Remote FDE role", "https://example.com/form")
    assert task["ai_meta"]["original_text"] == POST


# The made-up link is replaced by the one in the text, or left out when the text has none.
async def test_a_made_up_link_is_never_used(client, model):
    await signup(client, rules_only=False)
    model.replies = [
        ChangeRequest(reply="Ok.", actions=[PlanAction(type="create_task", title="Fill in the form", link="https://evil.example/x")]),
        ChangeRequest(reply="Ok.", actions=[PlanAction(type="create_task", title="Call the bank", link="https://evil.example/x")]),
    ]
    assert (await _chat(client, POST))["pending_approval"]["actions"][0]["link"] == "https://example.com/form"
    assert "link" not in (await _chat(client, "call the bank tomorrow"))["pending_approval"]["actions"][0]


async def test_quick_capture_keeps_exactly_the_tasks_the_model_found(client, model):
    await signup(client, rules_only=False)
    one = ExtractedTaskDraft(title="Fill in the FDE Google Form", source_phrase="have to fill the google form")
    model.replies = [TaskExtraction(tasks=[one])]
    created = (await client.post(f"{API}/assistant/capture", json={"text": POST})).json()["created"]
    assert [t["title"] for t in created] == ["Fill in the FDE Google Form"]


async def test_correcting_a_proposal_replaces_it(client, model):
    await signup(client, rules_only=False)
    model.replies = [
        ChangeRequest(reply="Two tasks.", actions=[PlanAction(type="create_task", title=t) for t in ("Read the post", "Fill in the form")]),
        ChangeRequest(reply="Just the form.", actions=[PlanAction(type="create_task", title="Fill in the form", priority=1)]),
    ]
    first = await _chat(client, POST)
    assert first["pending_approval"]["title"] == "Create 2 tasks"
    second = await _chat(client, "no, only 1", first["conversation_id"])
    assert "Read the post" in model.prompts[-1], "the model must see what it proposed before"
    assert second["pending_approval"]["title"] == "Create 1 task"
    await _decide(client, second, approved=True)
    assert await _titles(client) == ["Fill in the form"]
    task = (await client.get(f"{API}/tasks")).json()["items"][0]
    assert task["ai_meta"]["original_text"] == POST


async def test_delete_goes_to_trash_only_after_approval_and_can_be_narrowed(client, model):
    await signup(client, rules_only=False)
    for title in ("Junk one", "Junk two", "Keep me"):
        await client.post(f"{API}/tasks", json={"title": title})
    # Newest first: T1 = Keep me, T2 = Junk two, T3 = Junk one. T99 does not exist.
    model.replies = [ChangeRequest(reply="I'll delete the junk.", delete_task_ids=["T2", "T3", "T3", "T99"])]
    body = await _chat(client, "delete the junk tasks you created")
    assert [a["label"] for a in body["pending_approval"]["actions"]] == ["Move “Junk two” to Trash", "Move “Junk one” to Trash"]
    assert len(await _titles(client)) == 3
    # Approve, but take the second action out of the list.
    done = await _decide(client, body, approved=True, edits={"remove": [1]})
    assert "Junk two" in done["messages"][-1]["content"]
    assert await _titles(client) == ["Junk one", "Keep me"]
    assert [i["title"] for i in (await client.get(f"{API}/trash")).json()["items"]] == ["Junk two"]


async def test_rejecting_changes_nothing(client, model):
    await signup(client, rules_only=False)
    await client.post(f"{API}/tasks", json={"title": "Keep me"})
    model.replies = [ChangeRequest(reply="Delete it?", delete_task_ids=["T1"])]
    await _decide(client, await _chat(client, "delete all my tasks"), approved=False)
    assert await _titles(client) == ["Keep me"]


    stats = (await client.get(f"{API}/ai/usage")).json()
    assert stats["approval_count"] == 1 and stats["approval_rate"] == 0
async def test_plain_talk_gets_an_answer_not_a_task(client, model):
    await signup(client, rules_only=False)
    model.replies = [ChangeRequest(reply="Nice work!")]
    body = await _chat(client, "I had a really good day at work today")
    assert body["pending_approval"] is None and body["messages"][-1]["content"] == "Nice work!"
    assert await _titles(client) == []


async def test_changes_stay_inside_the_attached_tasks(client, model):
    await signup(client, rules_only=False)
    ids = [(await client.post(f"{API}/tasks", json={"title": t})).json()["id"] for t in ("Mine", "Other")]
    # "T1" is the only attached task; the second id is a real task that was not attached.
    model.replies = [ChangeRequest(reply="Deleting.", delete_task_ids=["T1", ids[1]])]
    body = await _chat(client, "delete these", task_ids=[ids[0]])
    assert [a["task_id"] for a in body["pending_approval"]["actions"]] == [ids[0]]
    assert "Other" not in model.prompts[-1]


# Without AI a delete is proposed only for attached tasks, where it is clear which ones are meant.
async def test_delete_without_ai_never_creates_a_task(client, user):
    task = (await client.post(f"{API}/tasks", json={"title": "Old"})).json()["id"]
    assert (await _chat(client, "delete the tasks about work"))["pending_approval"] is None
    body = await _chat(client, "delete these", task_ids=[task])
    assert [a["type"] for a in body["pending_approval"]["actions"]] == ["delete_task"]


async def test_order_and_repeats_survive_approval(client, model):
    await signup(client, rules_only=False)
    model.replies = [ChangeRequest(reply="Ok.", actions=[
        PlanAction(type="create_task", title="Send resume"),
        # ``after_action=0`` means: wait for the first action's task.
        PlanAction(type="create_task", title="Follow up", after_action=0, recurrence_freq="weekly"),
    ])]
    await _decide(client, await _chat(client, "send resume then follow up weekly"), approved=True)
    follow = next(t for t in (await client.get(f"{API}/tasks")).json()["items"] if t["title"] == "Follow up")
    assert [d["title"] for d in follow["depends_on"]] == ["Send resume"] and follow["recurrence"]["freq"] == "weekly"


async def test_chat_can_start_and_stop_a_daily_repeat(client, model):
    await signup(client, rules_only=False)
    task = (await client.post(f"{API}/tasks", json={"title": "Learn DSA"})).json()["id"]
    for freq, label in (("daily", "every day"), ("none", "stop repeating")):
        model.replies = [ChangeRequest(reply="Ok.", actions=[PlanAction(type="update_task", task_id="T1", recurrence_freq=freq)])]
        body = await _chat(client, "change how often I learn DSA")
        assert label in body["pending_approval"]["actions"][0]["label"]
        await _decide(client, body, approved=True)
        saved = (await client.get(f"{API}/tasks/{task}")).json()
        assert (saved["recurrence"] or {}).get("freq") == (None if freq == "none" else "daily")
        # Stopping the repeat keeps the due date.
        assert saved["due_at"]


# Intent decides which path of the graph runs: "ingest" may propose changes, "query" only answers.
@pytest.mark.parametrize("text,intent", [
    ("can you delete the 30 tasks you created?", "ingest"),
    ("no you created 30 task , you have to create only 1 to fill this for m", "ingest"),
    ("create a task to email the recruiter a message", "ingest"),
    ("How many tasks did I finish?", "query"),
    ("Draft a follow-up email to the recruiter", "email"),
    ("Plan my day", "plan"),
    (POST, "ingest"),
])
def test_intents(text, intent):
    assert detect_intent(text)[0] == intent
