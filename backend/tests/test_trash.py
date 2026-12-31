"""Trash: deleting is reversible, trashed items are invisible everywhere, and they expire.

A deleted row only gets a ``deleted_at`` date. ``app.core.db`` hides such rows from every ORM query, so code
that needs them asks for them with ``INCLUDE_TRASHED``.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select

from app.core.config import settings
from app.core.db import INCLUDE_TRASHED, SessionLocal
from app.core.timeutil import utcnow
from app.models.job import JobApplication
from app.models.productivity import Reminder
from app.models.task import Task
from app.services import tasks as task_service
from app.services import trash as trash_service
from tests.conftest import API, _make_client, signup


async def _task(client, title: str, **extra) -> dict:
    """Create a task and return it."""
    res = await client.post(f"{API}/tasks", json={"title": title, **extra})
    assert res.status_code == 201, res.text
    return res.json()


async def _titles(client, view: str = "all", **params) -> list[str]:
    """Task titles in one view, also checking that the total ignores trashed tasks."""
    body = (await client.get(f"{API}/tasks", params={"view": view, **params})).json()
    assert body["total"] == len(body["items"])
    return [t["title"] for t in body["items"]]


async def _trash(client) -> list[dict]:
    """What the user sees in the trash."""
    return (await client.get(f"{API}/trash")).json()["items"]


async def test_deleted_task_is_hidden_everywhere_and_restores_with_subtasks(client, user):
    due = (utcnow() + timedelta(days=2)).isoformat()
    parent = await _task(client, "Zebra report", due_at=due)
    dependent = await _task(client, "Send zebra report")
    await client.put(f"{API}/tasks/{dependent['id']}/dependencies", json={"depends_on": [parent["id"]]})
    assert (await client.get(f"{API}/tasks/{dependent['id']}")).json()["blocked"] is True
    sub = (await client.post(f"{API}/tasks/{parent['id']}/subtasks", json={"title": "Outline"})).json()
    lone = (await client.post(f"{API}/tasks/{parent['id']}/subtasks", json={"title": "Dropped earlier"})).json()
    assert (await client.delete(f"{API}/tasks/{lone['id']}")).status_code == 204

    assert (await client.delete(f"{API}/tasks/{parent['id']}")).status_code == 204
    assert (await client.get(f"{API}/tasks/{parent['id']}")).status_code == 404
    assert (await client.get(f"{API}/tasks/{sub['id']}")).status_code == 404
    assert await _titles(client) == ["Send zebra report"]
    assert await _titles(client, "upcoming") == []
    assert await _titles(client, search="zebra") == ["Send zebra report"]
    assert (await client.get(f"{API}/dashboard")).json()["counts"]["upcoming"] == 0
    assert (await client.get(f"{API}/tasks/{dependent['id']}")).json()["blocked"] is False
    assert "Zebra report" not in {t["title"] for t in (await client.get(f"{API}/settings/export")).json()["tasks"]}
    # Even a direct lookup misses the row, and its pending reminders are gone.
    async with SessionLocal() as db:
        assert await db.get(Task, uuid.UUID(parent["id"])) is None
        assert (await db.execute(select(func.count()).select_from(Reminder))).scalar_one() == 0

    items = await _trash(client)
    assert [i["title"] for i in items] == ["Zebra report"]
    res = await client.post(f"{API}/trash/restore", json={"task_ids": [parent["id"]]})
    assert res.json() == {"restored": 1}
    back = (await client.get(f"{API}/tasks/{parent['id']}")).json()
    assert [s["title"] for s in back["subtasks"]] == ["Outline"], "a subtask deleted earlier stays in the trash"
    assert [i["title"] for i in await _trash(client)] == ["Dropped earlier"]
    # Restoring creates the reminders again.
    async with SessionLocal() as db:
        assert (await db.execute(select(func.count()).select_from(Reminder))).scalar_one() > 0


async def test_bulk_delete_undo_and_empty_trash(client, user):
    tasks = [await _task(client, f"Bulk {i}") for i in range(4)]
    ids = [t["id"] for t in tasks]
    res = await client.post(f"{API}/tasks/bulk", json={"ids": ids, "action": "delete"})
    assert res.json()["affected"] == 4 and await _titles(client) == []
    assert (await client.post(f"{API}/trash/restore", json={"task_ids": ids})).json() == {"restored": 4}
    assert len(await _titles(client)) == 4

    await client.post(f"{API}/tasks/bulk", json={"ids": ids[:3], "action": "delete"})
    assert (await client.post(f"{API}/trash/purge", json={"task_ids": [ids[0], ids[3]]})).json() == {"deleted": 1}, "only trashed items"
    assert (await client.delete(f"{API}/trash")).json() == {"deleted": 2}
    assert await _trash(client) == [] and len(await _titles(client)) == 1


async def test_trash_is_private_to_each_user(client, user):
    task = await _task(client, "Private")
    await client.delete(f"{API}/tasks/{task['id']}")
    async with _make_client() as other:
        await signup(other, email="other@example.com")
        assert await _trash(other) == []
        for path in ("restore", "purge"):
            res = await other.post(f"{API}/trash/{path}", json={"task_ids": [task["id"]]})
            assert list(res.json().values()) == [0]
        assert (await other.delete(f"{API}/trash")).json() == {"deleted": 0}
    assert len(await _trash(client)) == 1


async def test_jobs_bulk_actions_and_restore(client, user):
    ids = []
    for company in ("Acme", "Globex"):
        res = await client.post(f"{API}/jobs", json={"company": company, "role": "Engineer"})
        ids.append(res.json()["id"])
    moved = await client.post(f"{API}/jobs/bulk", json={"ids": ids, "action": "stage", "stage": "applied"})
    assert moved.json() == {"affected": 2}
    assert (await client.post(f"{API}/jobs/bulk", json={"ids": ids, "action": "stage", "stage": "nope"})).status_code == 400
    assert (await client.post(f"{API}/jobs/bulk", json={"ids": ids, "action": "delete"})).json() == {"affected": 2}
    listing = (await client.get(f"{API}/jobs")).json()
    assert listing["total"] == 0 and sum(listing["stage_counts"].values()) == 0
    assert (await client.post(f"{API}/trash/restore", json={"job_ids": [ids[0]]})).json() == {"restored": 1}
    assert (await client.get(f"{API}/jobs/{ids[0]}")).json()["stage"] == "applied"


async def test_expired_items_are_purged_but_recent_ones_are_kept(client, user):
    old, recent = await _task(client, "Old"), await _task(client, "Recent")
    job = (await client.post(f"{API}/jobs", json={"company": "Acme", "role": "Dev"})).json()
    await client.post(f"{API}/tasks/{old['id']}/subtasks", json={"title": "Child"})
    await client.post(f"{API}/tasks/bulk", json={"ids": [old["id"], recent["id"]], "action": "delete"})
    await client.delete(f"{API}/jobs/{job['id']}")
    # Make the items look old enough to expire instead of waiting.
    long_ago = utcnow() - timedelta(days=settings.trash_retention_days + 1)
    async with SessionLocal() as db:
        for model, title in ((Task, "Old"), (Task, "Child"), (JobApplication, None)):
            stmt = select(model).execution_options(**INCLUDE_TRASHED)
            for row in (await db.execute(stmt)).scalars().unique():
                if title is None or row.title == title:
                    row.deleted_at = long_ago
        await db.commit()
        # Two, not three: the subtask goes with its parent and is not counted.
        assert await trash_service.purge_expired(db) == 2
        assert await trash_service.purge_expired(db) == 0
    assert [i["title"] for i in await _trash(client)] == ["Recent"]


async def test_deleting_the_next_recurrence_does_not_bring_it_back(client, user):
    due = (utcnow() + timedelta(hours=1)).isoformat()
    task = await _task(client, "Water plants", due_at=due, recurrence={"freq": "daily", "interval": 1})
    # Completing the task creates the next one, which the user then deletes.
    await client.post(f"{API}/tasks/{task['id']}/complete")
    (child,) = (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"]
    await client.delete(f"{API}/tasks/{child['id']}")
    # The scheduler's repair step must not see this as a missing repeat, not even once the trash is empty.
    async with SessionLocal() as db:
        assert await task_service.repair_missing_recurrences(db) == 0
    await client.delete(f"{API}/trash")
    async with SessionLocal() as db:
        assert await task_service.repair_missing_recurrences(db) == 0
    assert await _titles(client) == []
