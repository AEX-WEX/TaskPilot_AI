"""Categories, preferences, dashboard/analytics, summaries and export/import.

All numbers are checked against tasks created in the test, with the built-in rules (no model). Import must
give every row a new id and skip broken rows with a warning instead of failing.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.conftest import _make_client, signup

API = "/api/v1"


async def _task(client, title: str, **extra):
    """Create a task and return it."""
    res = await client.post(f"{API}/tasks", json={"title": title, **extra})
    assert res.status_code == 201, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Categories & tags
# ---------------------------------------------------------------------------

async def test_custom_category_lifecycle_stats_and_task_reassignment(client, user):
    created = await client.post(
        f"{API}/categories",
        json={
            "name": "Side Hustle",
            "description": "Freelance and consulting work",
            "color": "#123ABC",
            "keywords": ["client", "invoice", "proposal"],
            "base_weight": 10,
        },
    )
    assert created.status_code == 201, created.text
    cat = created.json()
    assert cat["slug"] == "side-hustle" and cat["name"] == "Side Hustle"
    assert cat["color"] == "#123ABC" and cat["keywords"] == ["client", "invoice", "proposal"]
    assert cat["is_system"] is False

    # Duplicate names (same slug) conflict.
    dup = await client.post(f"{API}/categories", json={"name": "side hustle", "color": "#000000"})
    assert dup.status_code == 409
    # Invalid colour / blank name rejected.
    assert (await client.post(f"{API}/categories", json={"name": "Bad Color", "color": "red"})).status_code == 422
    assert (await client.post(f"{API}/categories", json={"name": "!!!", "color": "#000000"})).status_code == 400

    # A task mentioning the keyword gets the custom category from the rule classifier.
    t = await _task(client, "Send the proposal to the client for the new website")
    assert t["category"]["slug"] == "side-hustle", t["category"]
    assert t["category_source"] == "rule"

    # Another task moved onto it manually, plus a completed one.
    t2 = await _task(client, "Random errand")
    moved = await client.patch(f"{API}/tasks/{t2['id']}", json={"category_id": cat["id"]})
    assert moved.status_code == 200, moved.text
    assert moved.json()["category"]["slug"] == "side-hustle"
    assert moved.json()["category_source"] == "user"
    await client.post(f"{API}/tasks/{t2['id']}/complete")

    cats = (await client.get(f"{API}/categories")).json()
    mine = next(c for c in cats if c["id"] == cat["id"])
    assert mine["active_count"] == 1 and mine["completed_count"] == 1 and mine["total_count"] == 2
    assert mine["completion_rate"] == 0.5

    # Rename + recolor.
    upd = await client.patch(f"{API}/categories/{cat['id']}", json={"name": "Consulting", "color": "#0F766E"})
    assert upd.status_code == 200 and upd.json()["name"] == "Consulting" and upd.json()["color"] == "#0F766E"
    # The slug stays stable so links keep working.
    assert upd.json()["slug"] == "side-hustle"

    # Deleting the category moves its tasks to "Other" instead of losing them.
    assert (await client.delete(f"{API}/categories/{cat['id']}")).status_code == 204
    after = (await client.get(f"{API}/tasks/{t['id']}")).json()
    assert after["category"]["slug"] == "other"
    assert after["category_source"] == "rule" and after["category_override"] is False
    done = (await client.get(f"{API}/tasks/{t2['id']}")).json()
    assert done["category"]["slug"] == "other" and done["status"] == "completed"

    # Reordering categories.
    ids = [c["id"] for c in (await client.get(f"{API}/categories")).json()]
    reordered = await client.post(f"{API}/categories/reorder", json={"ids": list(reversed(ids))})
    assert reordered.status_code == 200 and reordered.json()["updated"] == len(ids)
    new_order = [c["id"] for c in (await client.get(f"{API}/categories")).json()]
    assert new_order == list(reversed(ids))

    # Tags can be deleted by their owner only.
    tagged = await _task(client, "Tagged thing", tags=["temp-tag"])
    tag = next(x for x in (await client.get(f"{API}/tags")).json()["items"] if x["name"] == "temp-tag")
    other = await signup(email="tag-thief@example.com", name="Thief")
    try:
        assert (await other["client"].delete(f"{API}/tags/{tag['id']}")).status_code == 404
    finally:
        await other["client"].aclose()
    assert (await client.delete(f"{API}/tags/{tag['id']}")).status_code == 204
    assert [x["name"] for x in (await client.get(f"{API}/tasks/{tagged['id']}")).json()["tags"]] == []


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

async def test_preferences_defaults_updates_and_validation(client, user):
    prefs = (await client.get(f"{API}/settings/preferences")).json()
    assert prefs["reminder_lead_minutes"] == 60
    assert prefs["weights"] == {"deadline": 1.0, "impact": 1.0, "urgency": 1.0}
    assert prefs["daily_summary_enabled"] is True and prefs["weekly_summary_enabled"] is True
    assert prefs["workdays"] == [0, 1, 2, 3, 4]
    assert prefs["focus_categories"] == ["job-applications", "interviews", "professional-work"]

    upd = await client.patch(
        f"{API}/settings/preferences",
        json={
            "focus_categories": ["finance", "job-applications"],
            "weights": {"deadline": 9, "impact": -3, "urgency": 1.4, "ignored": 2},
            "reminder_lead_minutes": 25,
            "daily_summary_enabled": False,
            "daily_summary_time": "07:15",
            "weekly_summary_day": 6,
            "weekly_summary_time": "19:45",
            "work_start": "08:30",
            "work_end": "17:30",
            "workdays": [0, 1, 2, 3],
            "browser_notifications": False,
        },
    )
    assert upd.status_code == 200, upd.text
    p = upd.json()
    assert p["focus_categories"] == ["finance", "job-applications"]
    # Weights are clamped to 0..3 and unknown keys are dropped.
    assert p["weights"] == {"deadline": 3.0, "impact": 0.0, "urgency": 1.4}
    assert p["reminder_lead_minutes"] == 25 and p["daily_summary_enabled"] is False
    assert p["daily_summary_time"] == "07:15" and p["weekly_summary_day"] == 6
    assert p["work_start"] == "08:30" and p["work_end"] == "17:30" and p["workdays"] == [0, 1, 2, 3]
    assert p["browser_notifications"] is False

    # Persisted and partial updates leave other fields untouched.
    again = (await client.patch(f"{API}/settings/preferences", json={"browser_notifications": True})).json()
    assert again["browser_notifications"] is True and again["reminder_lead_minutes"] == 25

    # Invalid values are rejected.
    assert (await client.patch(f"{API}/settings/preferences", json={"daily_summary_time": "25:99"})).status_code == 422
    assert (await client.patch(f"{API}/settings/preferences", json={"reminder_lead_minutes": -5})).status_code == 422
    assert (await client.patch(f"{API}/settings/preferences", json={"weekly_summary_day": 9})).status_code == 422

    # Focus categories genuinely feed the priority engine: a finance task gets +5 impact.
    before = await _task(client, "Review the monthly budget")
    assert before["category"]["slug"] == "finance"
    score = before["priority_score"]
    await client.patch(f"{API}/settings/preferences", json={"focus_categories": []})
    after = await _task(client, "Review the monthly budget")
    assert after["priority_score"] < score, (after["priority_score"], score)


# ---------------------------------------------------------------------------
# Export / import
# ---------------------------------------------------------------------------

async def _seed_rich_data(client):
    """Fill an account with one of everything an export has to carry, and return the created rows."""
    custom = (
        await client.post(
            f"{API}/categories",
            json={"name": "Research", "color": "#6B7F9E", "keywords": ["paper", "literature"], "base_weight": 7},
        )
    ).json()
    parent = await _task(
        client,
        "Write the literature review",
        description="Summarize 8 papers",
        notes="Start with the RAG survey",
        category_id=custom["id"],
        priority=1,
        tags=["deep-work", "writing"],
        estimate_minutes=90,
        recurrence={"freq": "weekly", "interval": 1},
    )
    sub = (await client.post(f"{API}/tasks/{parent['id']}/subtasks", json={"title": "Collect 8 papers"})).json()
    other = await _task(client, "Book the dentist appointment", tags=["health"])
    dep = await client.put(f"{API}/tasks/{other['id']}/dependencies", json={"depends_on": [parent["id"]]})
    assert dep.status_code == 200
    completed = await _task(client, "Send the signed contract")
    await client.post(f"{API}/tasks/{completed['id']}/complete")
    archived = await _task(client, "Old idea for a podcast")
    await client.post(f"{API}/tasks/{archived['id']}/archive")
    job = (
        await client.post(
            f"{API}/jobs",
            json={
                "company": "Acme Robotics",
                "role": "AI Engineer",
                "stage": "applied",
                "recruiter_email": "dana@acmerobotics.example",
                "notes": "Referred by Sam",
            },
        )
    ).json()
    draft = (
        await client.post(f"{API}/jobs/{job['id']}/drafts/generate", json={"purpose": "follow_up"})
    ).json()
    await client.patch(f"{API}/settings/preferences", json={"focus_categories": ["research"], "reminder_lead_minutes": 30})
    return {"custom": custom, "parent": parent, "sub": sub, "other": other, "completed": completed, "archived": archived, "job": job, "draft": draft}


async def test_export_contains_everything_and_no_secrets(client, user):
    seed = await _seed_rich_data(client)
    res = await client.get(f"{API}/settings/export")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["format"] == "taskpilot-export" and data["version"] == 1
    assert data["user"]["email"] == user["email"] and "password" not in str(data["user"]).lower()
    assert data["preferences"]["reminder_lead_minutes"] == 30
    assert data["preferences"]["focus_categories"] == ["research"]

    slugs = {c["slug"] for c in data["categories"]}
    assert {"research", "other", "finance"} <= slugs

    by_title = {t["title"]: t for t in data["tasks"]}
    parent = by_title["Write the literature review"]
    assert parent["category_slug"] == "research" and parent["priority"] == 1 and parent["priority_override"] is True
    assert parent["description"] == "Summarize 8 papers" and parent["notes"] == "Start with the RAG survey"
    assert set(parent["tags"]) == {"deep-work", "writing"} and parent["estimate_minutes"] == 90
    assert parent["recurrence"]["freq"] == "weekly"
    assert [s["title"] for s in parent["subtasks"]] == ["Collect 8 papers"]
    assert by_title["Book the dentist appointment"]["depends_on"] == [parent["id"]]
    assert by_title["Send the signed contract"]["status"] == "completed" and by_title["Send the signed contract"]["completed_at"]
    assert by_title["Old idea for a podcast"]["status"] == "archived"
    # Subtasks are nested, never top-level rows.
    assert "Collect 8 papers" not in by_title
    assert [j["company"] for j in data["job_applications"]] == ["Acme Robotics"]
    assert len(data["email_drafts"]) == 1 and data["email_drafts"][0]["subject"] == seed["draft"]["subject"]
    # The whole payload is JSON round-trippable.
    assert isinstance(res.text, str) and len(res.text) > 500

    # Export is strictly per-user.
    other = await signup(email="exporter2@example.com", name="Other Exporter")
    try:
        empty = (await other["client"].get(f"{API}/settings/export")).json()
        assert empty["tasks"] == [] and empty["job_applications"] == [] and empty["email_drafts"] == []
        assert len(empty["categories"]) == 12  # only the seeded defaults
        assert empty["user"]["email"] == "exporter2@example.com"
    finally:
        await other["client"].aclose()


async def test_import_merge_roundtrip_and_replace(client):
    # Two accounts: one exports its data, the other imports it.
    donor = await signup(email="donor@example.com", name="Donor")
    receiver = await signup(email="receiver@example.com", name="Receiver")
    try:
        seed = await _seed_rich_data(donor["client"])
        export = (await donor["client"].get(f"{API}/settings/export")).json()

        rc = receiver["client"]
        # Receiver has their own existing task which merge mode must keep.
        own = (await rc.post(f"{API}/tasks", json={"title": "Receiver original task"})).json()

        merged = await rc.post(f"{API}/settings/import", json={"data": export, "mode": "merge"})
        assert merged.status_code == 200, merged.text
        counts = merged.json()["imported"]
        assert counts["categories"] == 1  # only the custom "research" category is new
        assert counts["tasks"] == 4 and counts["subtasks"] == 1
        assert counts["job_applications"] == 1 and counts["email_drafts"] == 1
        assert merged.json()["mode"] == "merge"

        items = (await rc.get(f"{API}/tasks", params={"view": "all"})).json()["items"]
        titles = {t["title"]: t for t in items}
        assert "Receiver original task" in titles
        imported_parent = titles["Write the literature review"]
        assert imported_parent["id"] != seed["parent"]["id"], "imported rows must get fresh ids"
        assert imported_parent["priority"] == 1 and imported_parent["priority_override"] is True
        assert imported_parent["category"]["slug"] == "research"
        assert imported_parent["recurrence"]["freq"] == "weekly"
        assert {t["name"] for t in imported_parent["tags"]} == {"deep-work", "writing"}
        detail = (await rc.get(f"{API}/tasks/{imported_parent['id']}")).json()
        assert [s["title"] for s in detail["subtasks"]] == ["Collect 8 papers"]
        other_imported = titles["Book the dentist appointment"]
        assert [d["id"] for d in other_imported["depends_on"]] == [imported_parent["id"]]
        # Completed/archived statuses round-trip.
        finished = (await rc.get(f"{API}/tasks", params={"view": "finished"})).json()["items"]
        assert [t["title"] for t in finished] == ["Send the signed contract"]
        archived = (await rc.get(f"{API}/tasks", params={"view": "archived"})).json()["items"]
        assert [t["title"] for t in archived] == ["Old idea for a podcast"]
        # Job + draft round-trip and stay linked to their fresh ids.
        jobs = (await rc.get(f"{API}/jobs")).json()["items"]
        assert len(jobs) == 1 and jobs[0]["company"] == "Acme Robotics" and jobs[0]["id"] != seed["job"]["id"]
        drafts = (await rc.get(f"{API}/emails")).json()
        assert len(drafts) == 1 and drafts[0]["job_application_id"] == jobs[0]["id"] and drafts[0]["status"] == "draft"

        # Merge mode keeps the receiver's own preferences; imported ones are ignored.
        rprefs = (await rc.get(f"{API}/settings/preferences")).json()
        assert rprefs["reminder_lead_minutes"] == 60

        # The donor's data is untouched by the receiver's import.
        donor_active = (await donor["client"].get(f"{API}/tasks", params={"view": "all"})).json()["items"]
        assert {t["title"] for t in donor_active} == {"Write the literature review", "Book the dentist appointment"}
        donor_finished = (await donor["client"].get(f"{API}/tasks", params={"view": "finished"})).json()["items"]
        assert [t["title"] for t in donor_finished] == ["Send the signed contract"]
        assert (await rc.get(f"{API}/tasks/{own['id']}")).status_code == 200

        # Replace mode wipes the receiver's previous tasks and applies imported preferences.
        replaced = await rc.post(f"{API}/settings/import", json={"data": export, "mode": "replace"})
        assert replaced.status_code == 200, replaced.text
        assert replaced.json()["imported"]["tasks"] == 4 and replaced.json()["imported"]["subtasks"] == 1
        after_titles = {t["title"] for t in (await rc.get(f"{API}/tasks", params={"view": "all"})).json()["items"]}
        assert after_titles == {"Write the literature review", "Book the dentist appointment"}
        assert (await rc.get(f"{API}/tasks/{own['id']}")).status_code == 404
        finished_after = (await rc.get(f"{API}/tasks", params={"view": "finished"})).json()["items"]
        archived_after = (await rc.get(f"{API}/tasks", params={"view": "archived"})).json()["items"]
        assert [t["title"] for t in finished_after] == ["Send the signed contract"]
        assert [t["title"] for t in archived_after] == ["Old idea for a podcast"]
        # No duplicate custom category after replace, and the 12 defaults are still there.
        cats = (await rc.get(f"{API}/categories")).json()
        assert sum(1 for c in cats if c["slug"] == "research") == 1
        assert all(any(c["slug"] == s for c in cats) for s in ("finance", "other", "interviews"))
        rprefs = (await rc.get(f"{API}/settings/preferences")).json()
        assert rprefs["reminder_lead_minutes"] == 30 and rprefs["focus_categories"] == ["research"]
        # Jobs after replace: only the imported one (no duplicates).
        jobs_after = (await rc.get(f"{API}/jobs")).json()["items"]
        assert len(jobs_after) == 1 and jobs_after[0]["company"] == "Acme Robotics"
    finally:
        await donor["client"].aclose()
        await receiver["client"].aclose()


async def test_import_validation_and_tolerance(client, user):
    # Not a TaskPilot export.
    r = await client.post(f"{API}/settings/import", json={"data": {"format": "other-app", "tasks": [], "categories": []}, "mode": "merge"})
    assert r.status_code == 400
    # Malformed lists.
    r = await client.post(f"{API}/settings/import", json={"data": {"tasks": "nope", "categories": []}, "mode": "merge"})
    assert r.status_code == 400
    # Unknown mode.
    r = await client.post(f"{API}/settings/import", json={"data": {"tasks": [], "categories": []}, "mode": "overwrite"})
    assert r.status_code == 400

    # Tolerant import: invalid entries are skipped with warnings, valid ones land.
    payload = {
        "format": "taskpilot-export",
        "version": 1,
        "categories": [
            {"name": "Reading List", "slug": "reading-list", "color": "not-a-color", "keywords": []},
            {"name": "", "slug": "ignored"},
        ],
        "tasks": [
            {"title": "   ", "priority": 1},
            {"title": "Valid imported task", "priority": 99, "status": "weird", "category_slug": "does-not-exist", "tags": ["a", "b"]},
            {"title": "Second valid task", "priority": "x", "depends_on": ["00000000-0000-0000-0000-000000000000", "self"]},
        ],
        "job_applications": [{"company": "", "role": "Ghost"}, {"company": "Umbrella", "role": "SRE", "stage": "bogus"}],
        "email_drafts": [{"subject": "Orphan draft", "body": "hi", "status": "draft"}],
    }
    res = await client.post(f"{API}/settings/import", json={"data": payload, "mode": "merge"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["imported"]["tasks"] == 2 and body["imported"]["categories"] == 1 and body["imported"]["job_applications"] == 1
    assert body["warnings"], "skipped rows should produce warnings"

    tasks = {t["title"]: t for t in (await client.get(f"{API}/tasks", params={"view": "all"})).json()["items"]}
    assert set(tasks) == {"Valid imported task", "Second valid task"}
    first = tasks["Valid imported task"]
    assert 0 <= first["priority"] <= 3 and first["status"] == "active"
    assert first["category"]["slug"] == "other", "unknown category slugs fall back to Other"
    assert {t["name"] for t in first["tags"]} == {"a", "b"}
    assert tasks["Second valid task"]["depends_on"] == []

    cat = next(c for c in (await client.get(f"{API}/categories")).json() if c["slug"] == "reading-list")
    assert cat["color"] == "#7A756B", "invalid colours are replaced with the default"
    job = (await client.get(f"{API}/jobs")).json()["items"][0]
    assert job["company"] == "Umbrella" and job["stage"] == "to_apply"


# ---------------------------------------------------------------------------
# Analytics & summaries
# ---------------------------------------------------------------------------

async def test_analytics_are_computed_from_real_tasks(client, user):
    # Empty state first.
    empty = (await client.get(f"{API}/analytics")).json()
    assert empty["totals"]["active"] == 0 and empty["totals"]["completed"] == 0
    assert len(empty["daily"]) == 30 and all(d["completed"] == 0 and d["created"] == 0 for d in empty["daily"])
    assert len(empty["by_category"]) == 12 and len(empty["by_priority"]) == 4 and len(empty["by_hour"]) == 24

    now = datetime.now(timezone.utc)
    # Three tasks completed today (one of them overdue when finished), two still active, one overdue.
    a = await _task(client, "Finish the report", due_at=(now - timedelta(days=1)).isoformat())
    b = await _task(client, "Reply to the recruiter", due_at=(now + timedelta(days=2)).isoformat())
    c = await _task(client, "Pay the electricity bill", due_at=(now + timedelta(days=1)).isoformat())
    d = await _task(client, "Fix critical outage in the API", due_at=(now + timedelta(hours=3)).isoformat())
    e = await _task(client, "Prepare for the Python interview tomorrow", due_at=(now + timedelta(days=1)).isoformat())
    f = await _task(client, "Plan the team offsite", due_at=(now - timedelta(days=3)).isoformat())
    await client.post(f"{API}/tasks/{a['id']}/complete")
    await client.post(f"{API}/tasks/{b['id']}/complete")
    await client.post(f"{API}/tasks/{c['id']}/complete")
    archived = await _task(client, "Archived note")
    await client.post(f"{API}/tasks/{archived['id']}/archive")

    res = await client.get(f"{API}/analytics", params={"days": 14})
    assert res.status_code == 200, res.text
    an = res.json()
    assert an["period"]["days"] == 14 and an["period"]["timezone"] == "UTC"
    assert len(an["daily"]) == 14
    t = an["totals"]
    assert t["active"] == 3 and t["completed"] == 3 and t["archived"] == 1
    assert t["overdue"] == 1  # f
    assert t["completed_in_window"] == 3 and t["created_in_window"] == 7
    assert t["completion_rate"] == 0.5  # 3 completed / (3 completed + 3 active)
    assert t["current_streak_days"] == 1 and t["longest_streak_days"] == 1
    assert t["active_without_due"] == 0 and t["overdue_avg_days"] >= 2.9
    assert t["on_time_rate"] == round(2 / 3, 3)  # a was completed after its due date
    assert t["completed_last_7_days"] == 3 and t["completed_previous_7_days"] == 0

    assert sum(d["completed"] for d in an["daily"]) == 3
    assert sum(d["created"] for d in an["daily"]) == 7
    assert an["daily"][-1]["completed"] == 3
    assert sum(h for h in an["by_hour"]) == 3

    by_priority = {p["priority"]: p for p in an["by_priority"]}
    assert set(by_priority) == {0, 1, 2, 3}
    assert sum(p["active"] + p["completed"] for p in by_priority.values()) == 6
    assert [p["code"] for p in an["by_priority"]] == ["P0", "P1", "P2", "P3"]
    assert sum(p["active"] for p in an["by_priority"] if p["priority"] <= 1) >= 1  # critical API outage ranks high

    by_cat = {c["slug"]: c for c in an["by_category"]}
    assert by_cat["finance"]["completed"] == 1
    assert by_cat["finance"]["avg_completion_hours"] is not None
    assert by_cat["interviews"]["active"] == 1
    assert sum(c["active"] for c in by_cat.values()) == 3

    # Window controls.
    assert (await client.get(f"{API}/analytics", params={"days": 7})).json()["period"]["days"] == 7
    assert len((await client.get(f"{API}/analytics", params={"days": 7})).json()["daily"]) == 7
    assert (await client.get(f"{API}/analytics", params={"days": 6})).status_code == 422
    assert (await client.get(f"{API}/analytics", params={"days": 181})).status_code == 422
    assert len((await client.get(f"{API}/analytics", params={"days": 180})).json()["daily"]) == 180

    # A second user has their own, empty analytics.
    other = await signup(email="analytics2@example.com", name="Other")
    try:
        other_an = (await other["client"].get(f"{API}/analytics")).json()
        assert other_an["totals"]["active"] == 0 and other_an["totals"]["completed"] == 0
    finally:
        await other["client"].aclose()
    # Only their dates and states matter; this keeps the names in use for the linter.
    _ = (d, e, f)


async def test_summaries_use_real_data_and_fall_back_to_rules(client, user):
    await _task(client, "Finish the report", due_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
    done = await _task(client, "Send the invoice")
    await client.post(f"{API}/tasks/{done['id']}/complete")

    # The rule summary must name the right period and use only the real tasks.
    for period, phrase in (("day", "today"), ("week", "this week"), ("month", "last 30 days")):
        res = await client.get(f"{API}/analytics/summary", params={"period": period, "ai": False})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["period"] == period and body["used_ai"] is False and body["provider"] == "rules"
        assert body["title"] and body["summary"]
        assert "Test" in body["summary"]  # first name of the account
        assert body["stats"]["completed_in_period"] == 1
        assert body["stats"]["active"] == 1 and body["stats"]["overdue"] == 1
        assert body["facts"]["completed_titles"] == ["Send the invoice"]
        assert body["facts"]["overdue_titles"] == ["Finish the report"]
        if period == "day":
            assert "today" in body["summary"].lower()
            assert "Send the invoice" in body["summary"] or "Finish the report" in body["summary"]
        if period == "month":
            assert "30 days" in body["summary"].lower()

    # AI requested but no provider configured -> deterministic fallback with an honest used_ai=False.
    fallback = (await client.get(f"{API}/analytics/summary", params={"period": "week", "ai": True})).json()
    assert fallback["used_ai"] is False and fallback["provider"] == "rules" and fallback["summary"]

    assert (await client.get(f"{API}/analytics/summary", params={"period": "year"})).status_code == 422
