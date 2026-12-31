"""Task links: found in pasted text, checked when typed, and the summary that replaces a pasted description.

A link from the model is used only if it is really in the text, and only http(s) links are saved. If the
model is down, a pasted post is saved unchanged so nothing is lost. ``model`` is the fake model fixture.
"""
from __future__ import annotations

import pytest

from app.agents.schemas import ExtractedTaskDraft, PostSummary, TaskExtraction
from app.llm_providers.base import ProviderError
from app.services.links import match_link, normalize_link, pick_link
from tests.conftest import API, signup
from tests.test_chat_changes import POST, model  # noqa: F401  (fixture)

# The link inside ``POST``.
LINK = "https://example.com/form"


# The best link is one to act on (apply, form, careers), not a home page. Email addresses and names like
# "Node.js/React" are not links.
@pytest.mark.parametrize("text,link", [
    ("Apply here: https://forms.gle/AbC12.", "https://forms.gle/AbC12"),
    ("Site https://acme.com and to apply: lnkd.in/gXy_9", "https://lnkd.in/gXy_9"),
    ("(see https://en.wikipedia.org/wiki/Graph_(maths))", "https://en.wikipedia.org/wiki/Graph_(maths)"),
    ("https://acme.com/about then https://acme.com/careers/12", "https://acme.com/careers/12"),
    ("Mail cv@acme.com/hr or use Node.js/React and/or ASP.NET/C#", None),
    ("nothing here", None),
])
def test_pick_link(text, link):
    assert pick_link(text) == link


def test_only_links_in_the_text_match():
    assert match_link("go to https://www.Acme.com/Jobs/", "acme.com/Jobs") == "https://www.Acme.com/Jobs/"
    assert match_link("go to https://acme.com/jobs", "https://acme.com/other") is None


# A missing https:// is added. Addresses that are not web pages (javascript:, data:, file:) are refused.
@pytest.mark.parametrize("value,link", [
    ("example.com/a", "https://example.com/a"), ("http://localhost:3000/x", "http://localhost:3000/x"), ("example.com:8080/a", "https://example.com:8080/a"),
    ("javascript:alert(1)", None), ("data:text/html,x", None), ("file:///c:/x", None), ("hello", None), ("a b.com", None), ("", None),
])
def test_normalize_link(value, link):
    assert normalize_link(value) == link


async def test_link_can_be_edited_and_must_be_a_web_address(client, user):
    task = (await client.post(f"{API}/tasks", json={"title": "Apply", "link": "example.com/a"})).json()
    path = f"{API}/tasks/{task['id']}"
    assert task["link"] == "https://example.com/a"
    assert (await client.patch(path, json={"link": "javascript:alert(1)"})).status_code == 422
    assert (await client.patch(path, json={"title": "Apply now"})).json()["link"] == "https://example.com/a"
    assert (await client.patch(path, json={"link": ""})).json()["link"] is None


async def test_quick_capture_keeps_the_summary_and_link(client, model):  # noqa: F811
    await signup(client, rules_only=False)
    model.replies = [TaskExtraction(tasks=[ExtractedTaskDraft(title="Fill in the form", description="- FDE role", link=LINK)])]
    [task] = (await client.post(f"{API}/assistant/capture", json={"text": POST, "pasted": True})).json()["created"]
    assert (task["description"], task["link"], task["ai_meta"]["original_text"]) == ("- FDE role", LINK, POST)


async def test_post_pasted_into_a_new_task_is_summarised(client, model):  # noqa: F811
    await signup(client, rules_only=False)
    model.replies = [PostSummary(description="- Remote role", link=LINK)]
    task = (await client.post(f"{API}/tasks", json={"title": "FDE role", "description": POST})).json()
    assert (task["description"], task["link"], task["ai_meta"]["original_text"]) == ("- Remote role", LINK, POST)
    assert "You summarise a text" in model.prompts[-1] and POST[:40] in model.prompts[-1]


async def test_summarise_an_existing_task(client, model):  # noqa: F811
    await signup(client, rules_only=False)
    task = (await client.post(f"{API}/tasks", json={"title": "Role", "description": "Short role text. More at https://example.com/form", "link": "https://mine.example/x"})).json()
    path = f"{API}/tasks/{task['id']}"
    model.replies = [PostSummary(description="- Short", link=LINK)]
    done = (await client.post(f"{path}/summarize")).json()
    assert done["description"] == "- Short" and done["ai_meta"]["original_text"].startswith("Short role text")
    assert done["link"] == "https://mine.example/x", "a link the user set stays"
    # More failures than calls, so the fake model never runs out of replies.
    model.replies = [ProviderError("down", kind="auth")] * 5
    assert (await client.post(f"{path}/summarize")).status_code == 503
    assert (await client.get(path)).json()["description"] == "- Short"
    empty = (await client.post(f"{API}/tasks", json={"title": "No text"})).json()
    assert (await client.post(f"{API}/tasks/{empty['id']}/summarize")).status_code == 400


async def test_a_pasted_post_is_saved_when_the_model_is_down(client, model):  # noqa: F811
    await signup(client, rules_only=False)
    # More failures than calls, so the fake model never runs out of replies.
    model.replies = [ProviderError("down", kind="auth")] * 5
    res = await client.post(f"{API}/tasks", json={"title": "FDE role", "description": POST})
    assert res.status_code == 201
    assert (res.json()["description"], res.json()["link"]) == (POST, LINK)


# Covers both kinds of copy: a duplicate and the next task of a daily repeat.
async def test_copies_keep_the_link(client, user):
    task = (await client.post(f"{API}/tasks", json={"title": "Practice", "link": LINK, "due_at": "2030-01-01T09:00:00Z", "recurrence": {"freq": "daily"}})).json()
    assert (await client.post(f"{API}/tasks/{task['id']}/duplicate")).json()["link"] == LINK
    assert (await client.post(f"{API}/tasks/{task['id']}/complete")).status_code == 200
    items = (await client.get(f"{API}/tasks")).json()["items"]
    assert len(items) >= 2 and all(t["link"] == LINK for t in items)
