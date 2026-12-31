"""Task CRUD, views, filters, priority engine, dependencies, recurrence and bulk actions.

Goes through the HTTP API with the built-in rules, so categories and priorities are predictable. A key rule:
a priority set by the user is never changed by the priority engine.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

API = "/api/v1"


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


async def _create(client, title: str, **extra):
    """Create a task and return it."""
    res = await client.post(f"{API}/tasks", json={"title": title, **extra})
    assert res.status_code == 201, res.text
    return res.json()


def _urgent_payload(title: str = "Urgent: fix critical production outage blocking customers", **extra):
    """A task that deterministically scores P0 under the default rule weights."""
    due = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    return {"title": title, "due_at": due, "estimate_minutes": 15, "tags": ["urgent"], **extra}


async def test_create_applies_rule_classification_and_priority(client, user):
    res = await client.post(
        f"{API}/tasks",
        json={
            "title": "Fix urgent production bug blocking the payment API",
            "description": "Hotfix needed for customers",
            "tags": ["hotfix", "backend"],
            "due_at": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
            "estimate_minutes": 15,
        },
    )
    assert res.status_code == 201, res.text
    t = res.json()
    assert t["status"] == "active"
    assert t["category"]["slug"] == "development-coding"
    assert t["category_source"] == "rule"
    assert t["priority"] == 0, f"urgent production outage with a near deadline should be P0, got P{t['priority']} ({t['priority_explanation']})"
    assert t["priority_code"] == f"P{t['priority']}"
    assert t["priority_source"] == "rule"
    assert t["priority_override"] is False
    assert t["priority_explanation"]
    assert isinstance(t["priority_factors"], list) and len(t["priority_factors"]) >= 1
    assert t["priority_score"] == sum(int(f.get("points", 0)) for f in t["priority_factors"])
    assert {x["name"] for x in t["tags"]} == {"hotfix", "backend"}
    assert t["priority_label"] in {"Critical", "High", "Medium", "Low"}

    # Long-horizon, low-signal note lands in a low band and is classified separately.
    low = await _create(client, "Read the saved article about gardening")
    assert low["priority"] >= 2
    assert low["category"]["slug"] in {"personal", "learning-research", "other"}


async def test_validation_and_not_found(client, user):
    assert (await client.post(f"{API}/tasks", json={"title": "   "})).status_code in (400, 422)
    assert (await client.post(f"{API}/tasks", json={"title": "x", "priority": 9})).status_code == 422
    missing = await client.get(f"{API}/tasks/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


async def test_update_and_manual_priority_override_is_never_silently_changed(client, user):
    t = await _create(client, "Fix critical bug in the deploy pipeline", description="blocks release")
    auto_priority = t["priority"]

    # Manual override through the dedicated endpoint.
    over = await client.post(f"{API}/tasks/{t['id']}/priority-override", json={"priority": 3})
    assert over.status_code == 200, over.text
    body = over.json()
    assert body["priority"] == 3 and body["priority_code"] == "P3"
    assert body["priority_override"] is True
    assert body["priority_source"] == "user"

    # Editing other fields (even ones that feed the priority engine) must not overwrite the override.
    due = datetime.now(timezone.utc) + timedelta(hours=2)
    patch = await client.patch(f"{API}/tasks/{t['id']}", json={"title": "Fix critical bug in deploy pipeline (renamed)", "due_at": _iso(due), "description": "urgent!"})
    assert patch.status_code == 200
    after = patch.json()
    assert after["priority"] == 3, "manual priority was silently changed"
    assert after["priority_override"] is True
    assert after["priority_source"] == "user"
    assert after["title"].endswith("(renamed)")

    # Resetting the override recomputes from the rules, ignoring the manual P3.
    reset = await client.delete(f"{API}/tasks/{t['id']}/priority-override")
    assert reset.status_code == 200
    re = reset.json()
    assert re["priority_override"] is False
    assert re["priority_source"] == "rule"
    assert re["priority"] != 3, "reset should recompute (P1 here), not keep the manual P3"
    assert re["priority"] == 1 and re["priority_score"] > t["priority_score"]

    # A plain PATCH that includes priority also counts as an explicit user override.
    patch2 = await client.patch(f"{API}/tasks/{t['id']}", json={"priority": 0})
    assert patch2.json()["priority"] == 0 and patch2.json()["priority_override"] is True
    assert patch2.json()["priority_source"] == "user"


async def test_complete_restore_archive_unarchive_and_finished_views(client, user):
    t = await _create(client, "Write the quarterly invoice")
    tid = t["id"]

    done = await client.post(f"{API}/tasks/{tid}/complete")
    assert done.status_code == 200
    assert done.json()["status"] == "completed" and done.json()["completed_at"]

    # Already completed -> idempotent
    again = await client.post(f"{API}/tasks/{tid}/complete")
    assert again.status_code == 200 and again.json()["status"] == "completed"

    finished = (await client.get(f"{API}/tasks", params={"view": "finished"})).json()
    assert [x["id"] for x in finished["items"]] == [tid]
    assert (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"] == []

    arch = await client.post(f"{API}/tasks/{tid}/archive")
    assert arch.json()["status"] == "archived"
    archived = (await client.get(f"{API}/tasks", params={"view": "archived"})).json()
    assert [x["id"] for x in archived["items"]] == [tid]
    assert (await client.get(f"{API}/tasks", params={"view": "finished"})).json()["items"] == []

    # Unarchiving something that was completed returns it to Finished, not Open.
    back = await client.post(f"{API}/tasks/{tid}/unarchive")
    assert back.json()["status"] == "completed"

    restored = await client.post(f"{API}/tasks/{tid}/restore")
    assert restored.json()["status"] == "active" and restored.json()["completed_at"] is None

    # Archiving an active task then unarchiving returns it to active.
    await client.post(f"{API}/tasks/{tid}/archive")
    un = await client.post(f"{API}/tasks/{tid}/unarchive")
    assert un.json()["status"] == "active"

    detail = (await client.get(f"{API}/tasks/{tid}")).json()
    actions = [a["action"] for a in detail.get("activity", [])]
    assert "completed" in actions and "archived" in actions and "restored" in actions


async def test_views_partition_tasks_by_due_date_and_priority(client, user):
    now = datetime.now(timezone.utc)
    # A time later today: noon, or two minutes from now if noon has passed (now, if that is already tomorrow).
    today_noon = now.replace(hour=12, minute=0, second=0, microsecond=0)
    if today_noon <= now:
        today_noon = now + timedelta(minutes=2) if (now + timedelta(minutes=2)).date() == now.date() else now
    inbox = await _create(client, "Undated idea for the website")
    today = await _create(client, "Submit expense report today", due_at=_iso(today_noon))
    soon = await _create(client, "Dentist appointment", due_at=_iso(now + timedelta(days=3)))
    overdue = await _create(client, "Pay the overdue electricity bill", due_at=_iso(now - timedelta(days=2)))
    finished = await _create(client, "Old done thing")
    await client.post(f"{API}/tasks/{finished['id']}/complete")
    archived = await _create(client, "Parked idea")
    await client.post(f"{API}/tasks/{archived['id']}/archive")

    # Ids shown in one view; the checks below compare sets because order does not matter here.
    async def ids(view: str, **params):
        res = await client.get(f"{API}/tasks", params={"view": view, **params})
        assert res.status_code == 200, res.text
        return {x["id"] for x in res.json()["items"]}

    assert await ids("inbox") == {inbox["id"]}
    today_ids = await ids("today")
    assert today["id"] in today_ids and overdue["id"] in today_ids
    assert inbox["id"] not in today_ids and soon["id"] not in today_ids
    upcoming_ids = await ids("upcoming")
    assert soon["id"] in upcoming_ids and today["id"] not in upcoming_ids
    all_ids = await ids("all")
    assert all_ids == {inbox["id"], today["id"], soon["id"], overdue["id"]}
    assert await ids("finished") == {finished["id"]}
    assert await ids("archived") == {archived["id"]}

    # Overdue flag on serialization
    od = (await client.get(f"{API}/tasks/{overdue['id']}")).json()
    assert od["is_overdue"] is True
    assert (await client.get(f"{API}/tasks/{today['id']}")).json()["is_overdue"] is False

    # High priority view: only P0/P1 active tasks
    hp = await _create(client, "Urgent: fix critical production outage NOW", due_at=_iso(now + timedelta(hours=1)))
    assert hp["priority"] <= 1, hp["priority_explanation"]
    hp_ids = await ids("high_priority")
    assert hp["id"] in hp_ids
    for other in (inbox, today, soon, overdue):
        if other["priority"] > 1:
            assert other["id"] not in hp_ids


async def test_search_filter_sort_pagination_and_counts(client, user):
    alpha = await _create(client, "Alpha task about invoices", tags=["finance"])
    beta = await _create(client, "Beta task about the api bug", tags=["code"])
    gamma = await _create(client, "Gamma task about invoices", tags=["finance", "code"])
    await client.patch(f"{API}/tasks/{gamma['id']}", json={"priority": 0})

    res = await client.get(f"{API}/tasks", params={"search": "invoices"})
    assert {x["id"] for x in res.json()["items"]} == {alpha["id"], gamma["id"]}
    assert res.json()["total"] == 2

    res = await client.get(f"{API}/tasks", params={"tag": "code"})
    assert {x["id"] for x in res.json()["items"]} == {beta["id"], gamma["id"]}

    res = await client.get(f"{API}/tasks", params={"priority": "0"})
    assert [x["id"] for x in res.json()["items"]] == [gamma["id"]]

    res = await client.get(f"{API}/tasks", params={"category": "development-coding"})
    dev_items = res.json()["items"]
    assert beta["id"] in {x["id"] for x in dev_items}
    assert all(x["category"]["slug"] == "development-coding" for x in dev_items)
    assert gamma["id"] not in {x["id"] for x in dev_items}  # invoices -> finance

    res = await client.get(f"{API}/tasks", params={"sort": "title"})
    assert [x["title"] for x in res.json()["items"]] == sorted([alpha["title"], beta["title"], gamma["title"]])

    page = (await client.get(f"{API}/tasks", params={"sort": "title", "limit": 2, "offset": 1})).json()
    assert len(page["items"]) == 2 and page["total"] == 3

    # Tags endpoint lists usage counts
    tags = (await client.get(f"{API}/tags")).json()["items"]
    counts = {t["name"]: t["count"] for t in tags}
    assert counts["finance"] == 2 and counts["code"] == 2


async def test_tags_are_upserted_and_removed_when_unused(client, user):
    t = await _create(client, "Tagged task", tags=["Home", "home", "  errands "])
    assert sorted(x["name"] for x in t["tags"]) == ["Home", "errands"]
    upd = await client.patch(f"{API}/tasks/{t['id']}", json={"tags": ["errands", "new-tag"]})
    assert sorted(x["name"] for x in upd.json()["tags"]) == ["errands", "new-tag"]
    # Unused tags stay in the vocabulary for autocomplete but their usage count drops to zero.
    counts = {x["name"]: x["count"] for x in (await client.get(f"{API}/tags")).json()["items"]}
    assert counts["new-tag"] == 1 and counts["errands"] == 1
    assert counts.get("Home", 0) == 0


async def test_subtasks_progress_and_exclusion_from_top_level_lists(client, user):
    parent = await _create(client, "Launch the new landing page")
    sub = await client.post(f"{API}/tasks/{parent['id']}/subtasks", json={"title": "Write hero copy"})
    assert sub.status_code == 201
    s1 = sub.json()
    s2 = (await client.post(f"{API}/tasks/{parent['id']}/subtasks", json={"title": "Pick screenshots"})).json()
    assert s1["parent_id"] == parent["id"]

    top = (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"]
    assert parent["id"] in {x["id"] for x in top}
    assert s1["id"] not in {x["id"] for x in top}

    detail = (await client.get(f"{API}/tasks/{parent['id']}")).json()
    assert len(detail["subtasks"]) == 2
    assert detail["subtask_counts"] == {"done": 0, "total": 2}

    await client.post(f"{API}/tasks/{s1['id']}/complete")
    # The other half of this conditional never runs: the second subtask is always archived. It still counts
    # in the total, but not as done.
    await client.post(f"{API}/tasks/{s2['id']}/delete" if False else f"{API}/tasks/{s2['id']}/archive")
    detail = (await client.get(f"{API}/tasks/{parent['id']}")).json()
    assert detail["subtask_counts"]["done"] == 1
    assert detail["subtask_counts"]["total"] == 2

    # Subtasks cannot be nested deeper than one level.
    nested = await client.post(f"{API}/tasks/{s1['id']}/subtasks", json={"title": "Too deep"})
    assert nested.status_code == 400


async def test_dependencies_blocking_cycle_detection_and_cleanup(client, user):
    a = await _create(client, "Design the schema")
    b = await _create(client, "Build the API endpoints")
    c = await _create(client, "Write integration tests")

    res = await client.put(f"{API}/tasks/{b['id']}/dependencies", json={"depends_on": [a["id"]]})
    assert res.status_code == 200, res.text
    b2 = res.json()
    assert b2["blocked"] is True
    assert [d["id"] for d in b2["depends_on"]] == [a["id"]]
    assert [d["id"] for d in b2["blocks"]] == []

    a2 = (await client.get(f"{API}/tasks/{a['id']}")).json()
    assert [x["id"] for x in a2["blocks"]] == [b["id"]]
    assert a2["blocked"] is False

    # Transitive chain c -> b -> a
    await client.put(f"{API}/tasks/{c['id']}/dependencies", json={"depends_on": [b["id"]]})
    assert (await client.get(f"{API}/tasks/{c['id']}")).json()["blocked"] is True

    # Cycles are rejected (a -> b would close a loop, and self-dependency too)
    cyc = await client.put(f"{API}/tasks/{a['id']}/dependencies", json={"depends_on": [b["id"]]})
    assert cyc.status_code in (400, 409), cyc.text
    assert any(w in cyc.json()["error"]["message"].lower() for w in ("cycle", "circular"))
    self_dep = await client.put(f"{API}/tasks/{a['id']}/dependencies", json={"depends_on": [a["id"]]})
    assert self_dep.status_code in (400, 409), self_dep.text

    # Unknown dependency id -> 404
    missing = await client.put(f"{API}/tasks/{a['id']}/dependencies", json={"depends_on": ["00000000-0000-0000-0000-000000000000"]})
    assert missing.status_code == 404

    # Completing the prerequisite unblocks the dependent task
    await client.post(f"{API}/tasks/{a['id']}/complete")
    b3 = (await client.get(f"{API}/tasks/{b['id']}")).json()
    assert b3["blocked"] is False
    # Dependencies created at task creation time are honoured too
    d = await _create(client, "Deploy to production", depends_on=[c["id"]])
    assert d["blocked"] is True

    # Deleting a dependency removes edges without errors
    await client.delete(f"{API}/tasks/{c['id']}")
    d2 = (await client.get(f"{API}/tasks/{d['id']}")).json()
    assert d2["blocked"] is False and d2["depends_on"] == []


async def test_recurring_task_spawns_next_occurrence_on_completion(client, user):
    now = datetime.now(timezone.utc)
    res = await client.post(
        f"{API}/tasks",
        json={
            "title": "Daily standup notes",
            "due_at": _iso(now - timedelta(hours=1)),
            "recurrence": {"freq": "daily", "interval": 1},
        },
    )
    assert res.status_code == 201, res.text
    t = res.json()
    assert t["recurrence"]["freq"] == "daily" and t["recurrence"]["interval"] == 1

    done = (await client.post(f"{API}/tasks/{t['id']}/complete")).json()
    assert done["status"] == "completed"

    active = (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"]
    followers = [x for x in active if x["recurrence_parent_id"] == t["id"]]
    assert len(followers) == 1
    nxt = followers[0]
    assert nxt["title"] == "Daily standup notes"
    assert nxt["status"] == "active"
    assert datetime.fromisoformat(nxt["due_at"]) > now
    assert nxt["recurrence"]["freq"] == "daily"

    # Completing the same task again (idempotent) does not spawn a duplicate.
    await client.post(f"{API}/tasks/{t['id']}/complete")
    active = (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"]
    assert len([x for x in active if x["recurrence_parent_id"] == t["id"]]) == 1

    # Recurrence with an end date in the past does not spawn.
    old = await client.post(
        f"{API}/tasks",
        json={
            "title": "Old weekly review",
            "due_at": _iso(now - timedelta(days=10)),
            "recurrence": {"freq": "weekly", "until": _iso(now - timedelta(days=5))},
        },
    )
    await client.post(f"{API}/tasks/{old.json()['id']}/complete")
    active = (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"]
    assert not [x for x in active if x["recurrence_parent_id"] == old.json()["id"]]


async def test_duplicate_delete_reorder_and_bulk_actions(client, user):
    a = await _create(client, "First task", tags=["one"])
    b = await _create(client, "Second task")
    c = await _create(client, "Third task")

    dup = await client.post(f"{API}/tasks/{a['id']}/duplicate")
    assert dup.status_code == 201
    clone = dup.json()
    assert clone["id"] != a["id"] and clone["title"].endswith("(copy)") and clone["tags"]

    # Delete
    dele = await client.delete(f"{API}/tasks/{clone['id']}")
    assert dele.status_code == 204
    assert (await client.get(f"{API}/tasks/{clone['id']}")).status_code == 404

    # Reorder (manual sort)
    reorder = await client.post(f"{API}/tasks/reorder", json={"ids": [c["id"], a["id"], b["id"]]})
    assert reorder.status_code == 200 and reorder.json()["updated"] == 3
    ordered = (await client.get(f"{API}/tasks", params={"sort": "manual"})).json()["items"]
    assert [x["id"] for x in ordered] == [c["id"], a["id"], b["id"]]

    # Bulk: priority
    res = await client.post(f"{API}/tasks/bulk", json={"ids": [a["id"], b["id"]], "action": "priority", "priority": 0})
    assert res.status_code == 200, res.text
    assert res.json()["affected"] == 2
    for tid in (a["id"], b["id"]):
        t = (await client.get(f"{API}/tasks/{tid}")).json()
        assert t["priority"] == 0 and t["priority_override"] is True

    # Bulk: today sets a due date inside today (timezone aware)
    res = await client.post(f"{API}/tasks/bulk", json={"ids": [a["id"], c["id"]], "action": "today"})
    assert res.json()["affected"] == 2
    now = datetime.now(timezone.utc)
    for tid in (a["id"], c["id"]):
        t = (await client.get(f"{API}/tasks/{tid}")).json()
        assert t["due_at"] is not None and abs((datetime.fromisoformat(t["due_at"]) - now).total_seconds()) < 24 * 3600

    # Bulk: complete then restore
    res = await client.post(f"{API}/tasks/bulk", json={"ids": [a["id"], b["id"], c["id"]], "action": "complete"})
    assert res.json()["affected"] == 3
    assert len((await client.get(f"{API}/tasks", params={"view": "finished"})).json()["items"]) == 3
    res = await client.post(f"{API}/tasks/bulk", json={"ids": [a["id"], b["id"]], "action": "restore"})
    assert res.json()["affected"] == 2

    # Bulk: archive / unarchive
    res = await client.post(f"{API}/tasks/bulk", json={"ids": [b["id"]], "action": "archive"})
    assert res.json()["affected"] == 1
    assert b["id"] in {x["id"] for x in (await client.get(f"{API}/tasks", params={"view": "archived"})).json()["items"]}
    res = await client.post(f"{API}/tasks/bulk", json={"ids": [b["id"]], "action": "unarchive"})
    assert res.json()["affected"] == 1

    # Bulk: delete
    res = await client.post(f"{API}/tasks/bulk", json={"ids": [b["id"]], "action": "delete"})
    assert res.json()["affected"] == 1
    assert (await client.get(f"{API}/tasks/{b['id']}")).status_code == 404

    # Clear completed removes only finished tasks
    cleared = await client.post(f"{API}/tasks/clear-completed")
    assert cleared.status_code == 200 and cleared.json()["deleted"] == 1  # only c is still finished; a was restored
    remaining = (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"]
    assert {x["id"] for x in remaining} == {a["id"]}


async def test_suggested_due_accept_and_dismiss(client, user):
    # Make finance a focus category so the undated urgent finance task reaches P1.
    prefs = await client.patch(f"{API}/settings/preferences", json={"focus_categories": ["finance"]})
    assert prefs.status_code == 200, prefs.text

    urgent = await _create(
        client,
        "Urgent: pay overdue invoice and tax before deadline",
        estimate_minutes=15,
        tags=["urgent"],
    )
    assert urgent["priority"] == 1, urgent["priority_explanation"]
    assert urgent["suggested_due_at"] is not None and urgent["suggested_due_reason"]

    accepted = await client.post(f"{API}/tasks/{urgent['id']}/suggested-due/accept")
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["due_at"] is not None
    assert body["suggested_due_at"] is None and body["suggested_due_reason"] is None
    assert body["priority"] == 0, "accepting a near due date should raise the recomputed score"

    urgent2 = await _create(
        client,
        "Urgent: urgent tax invoice overdue, critical deadline",
        estimate_minutes=15,
        tags=["urgent"],
    )
    assert urgent2["suggested_due_at"] is not None, urgent2["priority_explanation"]
    dismissed = await client.post(f"{API}/tasks/{urgent2['id']}/suggested-due/dismiss")
    assert dismissed.status_code == 200
    assert dismissed.json()["suggested_due_at"] is None
    assert dismissed.json()["due_at"] is None


async def test_task_attachments_upload_download_and_delete(client, user, auth):
    t = await _create(client, "Prepare the conference talk")
    files = {"file": ("notes.txt", b"hello attachment world", "text/plain")}
    up = await client.post(f"{API}/tasks/{t['id']}/attachments", files=files)
    assert up.status_code == 201, up.text
    att = up.json()
    assert att["filename"] == "notes.txt" and att["size_bytes"] == len(b"hello attachment world")

    listed = (await client.get(f"{API}/tasks/{t['id']}/attachments")).json()
    assert [a["id"] for a in listed] == [att["id"]]
    detail = (await client.get(f"{API}/tasks/{t['id']}")).json()
    assert len(detail["attachments"]) == 1

    dl = await client.get(f"{API}/tasks/attachments/{att['id']}/download")
    assert dl.status_code == 200 and dl.content == b"hello attachment world"

    # Another user cannot download it.
    from tests.conftest import _make_client, signup

    other = await signup(email="nosy@example.com", name="Nosy")
    try:
        assert (await other["client"].get(f"{API}/tasks/attachments/{att['id']}/download")).status_code == 404
    finally:
        await other["client"].aclose()

    rem = await client.delete(f"{API}/tasks/attachments/{att['id']}")
    assert rem.status_code == 204
    assert (await client.get(f"{API}/tasks/{t['id']}/attachments")).json() == []
    assert (await client.get(f"{API}/tasks/attachments/{att['id']}/download")).status_code == 404


async def test_dashboard_and_recent_activity(client, user):
    t = await _create(client, "Ship the release notes")
    await client.post(f"{API}/tasks/{t['id']}/complete")
    dash = await client.get(f"{API}/dashboard")
    assert dash.status_code == 200
    d = dash.json()
    assert d["counts"]["active"] == 0 and d["counts"]["completed_total"] == 1
    assert d["counts"]["completed_today"] == 1
    assert d["counts"]["overdue"] == 0 and d["counts"]["inbox"] == 0
    assert any(x["id"] == t["id"] for x in d["completed_today"])
    assert isinstance(d["categories"], list) and len(d["categories"]) == 12
    assert d["copilot_brief"]["used_ai"] is False and d["copilot_brief"]["summary"]
    assert d["timezone"] == "UTC"

    activity = (await client.get(f"{API}/tasks/activity/recent")).json()["items"]
    assert any(a["action"] == "completed" and a["task_id"] == t["id"] for a in activity)


# A task due earlier today is both overdue and due today. The runway must list it once.
async def test_task_due_earlier_today_is_on_the_runway_once(client, user):
    now = datetime.now(timezone.utc)
    for title, due in (("Just missed", now - timedelta(seconds=1)), ("Old", now - timedelta(days=2))):
        res = await client.post(f"{API}/tasks", json={"title": title, "due_at": due.isoformat(), "estimate_minutes": 30})
        assert res.status_code == 201
    dash = (await client.get(f"{API}/dashboard")).json()
    assert [t["title"] for t in dash["runway"]] == ["Old", "Just missed"]
    assert dash["counts"]["overdue"] == 2 and dash["counts"]["due_today"] == 1
    assert 60 in (dash.get("focus_minutes_today"), dash["counts"].get("focus_minutes_today"))
