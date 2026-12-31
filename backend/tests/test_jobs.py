"""Job application pipeline, JD parsing, resumes, grounded drafts and the send-approval boundary.

Main rule: an email leaves only after ``confirm=true``, and a sent draft can never be changed or resent.
Gmail is faked at the HTTP client, so the real message is built but nothing is sent. The document tests
cover the resume and cover letter library and the copies made for each application.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.conftest import _make_client, signup

API = "/api/v1"

# A job description with a clear value for each field the rule parser looks for.
JD_TEXT = """Job Title: Senior AI Engineer
Company: Acme Robotics
Location: Remote (EU)
Contact: dana@acmerobotics.example
Apply at https://acmerobotics.example/careers/ai-engineer

We are looking for an engineer to build LLM applications with Python, FastAPI, LangGraph,
PostgreSQL, Docker and Kubernetes. You will own the RAG pipeline and work closely with product.
Strong communication and leadership skills are valued.
"""


async def _job(client, **overrides):
    """Create an application (Acme Robotics by default) and return it."""
    payload = {
        "company": "Acme Robotics",
        "role": "AI Engineer",
        "stage": "to_apply",
        "recruiter_name": "Dana Scully",
        "recruiter_email": "dana@acmerobotics.example",
        "location": "Remote",
        **overrides,
    }
    res = await client.post(f"{API}/jobs", json=payload)
    assert res.status_code == 201, res.text
    return res.json()


async def test_parse_job_description_with_rules(client, user):
    res = await client.post(f"{API}/jobs/parse-jd", json={"text": JD_TEXT})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["provider"] == "rules" and body["used_ai"] is False
    assert body["company"] == "Acme Robotics"
    assert body["role"] == "Senior AI Engineer"
    assert body["location"].lower().startswith("remote")
    assert body["recruiter_email"] == "dana@acmerobotics.example"
    assert body["application_link"] == "https://acmerobotics.example/careers/ai-engineer"
    assert body["suggested_follow_up_days"] == 5
    skills = {s.lower() for s in body["skills"]}
    assert {"python", "fastapi", "langgraph", "postgresql", "docker", "kubernetes", "rag"} <= skills
    assert body["notes"]

    # Too-short input is refused by validation.
    assert (await client.post(f"{API}/jobs/parse-jd", json={"text": "too short"})).status_code == 422


async def test_create_job_from_parsed_description_and_validation(client, user):
    parsed = (await client.post(f"{API}/jobs/parse-jd", json={"text": JD_TEXT})).json()
    job = await _job(
        client,
        company=parsed["company"],
        role=parsed["role"],
        recruiter_email=parsed["recruiter_email"],
        job_description=JD_TEXT,
        application_link=parsed["application_link"],
        location=parsed["location"],
        source="jd_parser",
        ai_meta={"provider": parsed["provider"]},
    )
    assert job["stage"] == "to_apply" and job["stage_label"] == "To Apply"
    assert job["applied_at"] is None
    assert job["resume"] is None and job["linked_tasks_count"] == 0
    assert job["follow_up_overdue"] is False
    assert [e["type"] for e in job["events"]] == ["created"]
    assert job["source"] == "jd_parser"

    # Non-"to_apply" stages mark the job as applied immediately.
    applied = await _job(client, company="Globex", role="Backend Engineer", stage="applied")
    assert applied["applied_at"] is not None
    assert {e["type"] for e in applied["events"]} == {"created", "applied"}

    # Validation errors are structured 422s.
    bad_stage = await client.post(f"{API}/jobs", json={"company": "X", "role": "Y", "stage": "dreaming"})
    assert bad_stage.status_code == 422
    blank = await client.post(f"{API}/jobs", json={"company": "   ", "role": "Y"})
    assert blank.status_code == 422
    bad_email = await client.post(f"{API}/jobs", json={"company": "X", "role": "Y", "recruiter_email": "not-an-email"})
    assert bad_email.status_code == 422

    listing = (await client.get(f"{API}/jobs")).json()
    assert listing["total"] == 2
    assert listing["stage_counts"]["to_apply"] == 1 and listing["stage_counts"]["applied"] == 1
    assert set(listing["stage_counts"]) == {
        "to_apply", "applied", "follow_up_required", "interview_scheduled",
        "interview_completed", "offer_received", "rejected", "withdrawn",
    }


async def test_jobs_are_isolated_per_user(client, user):
    job = await _job(client)
    other = await signup(email="other-recruiter@example.com", name="Other")
    try:
        oc = other["client"]
        jid = job["id"]
        assert (await oc.get(f"{API}/jobs/{jid}")).status_code == 404
        assert (await oc.patch(f"{API}/jobs/{jid}", json={"company": "Hijack"})).status_code == 404
        assert (await oc.post(f"{API}/jobs/{jid}/stage", json={"stage": "offer_received"})).status_code == 404
        assert (await oc.post(f"{API}/jobs/{jid}/notes", json={"note": "hi"})).status_code == 404
        assert (await oc.post(f"{API}/jobs/{jid}/drafts/generate", json={"purpose": "follow_up"})).status_code == 404
        assert (await oc.get(f"{API}/jobs/{jid}/drafts")).status_code == 404
        assert (await oc.delete(f"{API}/jobs/{jid}")).status_code == 404
        assert (await oc.get(f"{API}/jobs")).json()["total"] == 0
        assert (await oc.get(f"{API}/emails")).json() == []
        # Draft belonging to the first user is not addressable either.
        draft = (await client.post(f"{API}/jobs/{jid}/drafts/generate", json={"purpose": "follow_up"})).json()
        assert (await oc.get(f"{API}/emails/{draft['id']}")).status_code == 404
        assert (await oc.patch(f"{API}/emails/{draft['id']}", json={"subject": "Mine"})).status_code == 404
        assert (await oc.post(f"{API}/emails/{draft['id']}/send", json={"confirm": True})).status_code == 404
        assert (await oc.delete(f"{API}/emails/{draft['id']}")).status_code == 404
    finally:
        await other["client"].aclose()


async def test_stage_progression_dates_notes_and_timeline(client, user):
    job = await _job(client)
    jid = job["id"]

    # to_apply -> applied auto-fills applied_at and a 7-day follow-up date, with an event.
    applied = (await client.post(f"{API}/jobs/{jid}/stage", json={"stage": "applied", "note": "Submitted via careers page"})).json()
    assert applied["stage"] == "applied" and applied["stage_label"] == "Applied"
    assert applied["applied_at"] is not None
    fu = datetime.fromisoformat(applied["follow_up_at"])
    assert timedelta(days=6) < fu - datetime.now(timezone.utc) < timedelta(days=8)
    ev = [e for e in applied["events"] if e["type"] == "stage_changed"][-1]
    assert ev["from_stage"] == "to_apply" and ev["to_stage"] == "applied"
    assert ev["note"] == "Submitted via careers page"

    # Move to interview_scheduled with explicit interview date.
    interview_at = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()
    upd = await client.patch(f"{API}/jobs/{jid}", json={"interview_at": interview_at, "notes": "Panel with the ML team"})
    assert upd.status_code == 200
    moved = (await client.post(f"{API}/jobs/{jid}/stage", json={"stage": "interview_scheduled"})).json()
    assert moved["stage_label"] == "Interview Scheduled"
    assert moved["interview_at"] is not None

    # A note adds a timeline entry; blank notes are rejected.
    assert (await client.post(f"{API}/jobs/{jid}/notes", json={"note": "Recruiter said feedback by Friday"})).status_code == 200
    assert (await client.post(f"{API}/jobs/{jid}/notes", json={"note": "   "})).status_code == 400
    with_note = (await client.get(f"{API}/jobs/{jid}")).json()
    assert "Recruiter said feedback by Friday" in [e["note"] for e in with_note["events"]]

    types = [e["type"] for e in with_note["events"]]
    assert types[0] == "created"
    assert types.count("stage_changed") == 2
    assert "note" in types and "updated" in types
    # Events are returned in chronological order.
    stamps = [datetime.fromisoformat(e["created_at"]) for e in with_note["events"]]
    assert stamps == sorted(stamps)

    # Invalid stage for change_stage -> 400; PATCH -> 422.
    assert (await client.post(f"{API}/jobs/{jid}/stage", json={"stage": "ghosted"})).status_code in (400, 422)
    assert (await client.patch(f"{API}/jobs/{jid}", json={"stage": "ghosted"})).status_code == 422

    # PATCH to a new stage records an event too.
    patched = (await client.patch(f"{API}/jobs/{jid}", json={"stage": "offer_received", "company": "Acme Robotics Inc"})).json()
    assert patched["stage"] == "offer_received" and patched["company"] == "Acme Robotics Inc"
    assert [e for e in patched["events"] if e["type"] == "stage_changed"][-1]["to_stage"] == "offer_received"

    # Follow-up overdue flag reflects the stored date.
    past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    overdue = await client.post(f"{API}/jobs", json={"company": "Old Co", "role": "Dev", "stage": "applied", "follow_up_at": past})
    assert overdue.json()["follow_up_overdue"] is True

    # Delete removes the job from listing and GET.
    assert (await client.delete(f"{API}/jobs/{jid}")).status_code == 204
    assert (await client.get(f"{API}/jobs/{jid}")).status_code == 404


async def test_stage_filter_search_active_only_and_reorder(client, user):
    a = await _job(client, company="Acme Robotics", role="AI Engineer", stage="applied")
    b = await _job(client, company="Globex", role="Data Analyst", stage="interview_scheduled")
    c = await _job(client, company="Initech", role="Platform Engineer", stage="rejected")
    d = await _job(client, company="Umbrella", role="MLOps Engineer", stage="offer_received")

    def ids(items):
        return [x["id"] for x in items]

    everything = (await client.get(f"{API}/jobs")).json()
    assert everything["total"] == 4 and ids(everything["items"]) == [a["id"], b["id"], c["id"], d["id"]]

    applied = (await client.get(f"{API}/jobs", params={"stage": "applied"})).json()
    assert ids(applied["items"]) == [a["id"]]
    # stage_counts always reflect the full pipeline, not the filtered slice.
    assert applied["stage_counts"]["applied"] == 1 and applied["stage_counts"]["rejected"] == 1

    active = (await client.get(f"{API}/jobs", params={"active_only": True})).json()
    assert ids(active["items"]) == [a["id"], b["id"]]

    searched = (await client.get(f"{API}/jobs", params={"search": "engineer"})).json()
    assert ids(searched["items"]) == [a["id"], c["id"], d["id"]]
    company = (await client.get(f"{API}/jobs", params={"search": "ACME"})).json()
    assert ids(company["items"]) == [a["id"]]

    assert (await client.get(f"{API}/jobs", params={"stage": "nonsense"})).status_code == 400

    # Manual ordering.
    reorder = await client.post(f"{API}/jobs/reorder", json={"ids": [d["id"], b["id"], a["id"], c["id"]]})
    assert reorder.status_code == 200 and reorder.json()["updated"] == 4
    listed = (await client.get(f"{API}/jobs")).json()
    assert ids(listed["items"]) == [d["id"], b["id"], a["id"], c["id"]]


async def test_resume_upload_draft_editing_and_discard(client, user):
    job = await _job(client, stage="applied", job_description=JD_TEXT)
    jid = job["id"]

    # Unsupported resume type is refused.
    bad = await client.post(f"{API}/jobs/{jid}/resume", files={"file": ("photo.png", b"\x89PNG", "image/png")})
    assert bad.status_code == 400

    resume_text = "Jordan Pilot\nSenior AI Engineer\nSkills: Python, LangGraph, FastAPI, PostgreSQL, Kubernetes.\nBuilt RAG systems."
    up = await client.post(f"{API}/jobs/{jid}/resume", files={"file": ("resume.txt", resume_text.encode(), "text/plain")})
    assert up.status_code == 201, up.text
    ref = up.json()
    assert ref["filename"] == "resume.txt" and ref["kind"] == "resume"
    assert ref["size_bytes"] == len(resume_text.encode())

    listed_atts = (await client.get(f"{API}/jobs/{jid}/attachments")).json()
    assert [a["id"] for a in listed_atts] == [ref["id"]]
    refreshed = (await client.get(f"{API}/jobs/{jid}")).json()
    assert refreshed["resume"]["id"] == ref["id"]
    assert "resume_uploaded" in [e["type"] for e in refreshed["events"]]

    # Generate a grounded application draft.
    gen = await client.post(
        f"{API}/jobs/{jid}/drafts/generate",
        json={"purpose": "application", "tone": "warm", "instructions": "Mention I can start in March."},
    )
    assert gen.status_code == 201, gen.text
    draft = gen.json()
    assert draft["status"] == "draft" and draft["sent_at"] is None
    assert draft["job_application_id"] == jid
    assert draft["to_email"] == "dana@acmerobotics.example"
    assert "AI Engineer" in draft["subject"]
    assert "Acme Robotics" in draft["body"] and "Dana Scully" in draft["body"]
    assert "Jordan" not in draft["body"]  # the account name is used, not the resume name
    assert user["user"]["name"] in draft["body"]
    assert draft["generated_by"].startswith("rules")
    assert draft["provider"] == "gmail"

    # All supported purposes produce distinct, relevant drafts.
    bodies = {}
    for purpose in ("follow_up", "thank_you", "interview_confirmation", "negotiation"):
        r = await client.post(f"{API}/jobs/{jid}/drafts/generate", json={"purpose": purpose})
        assert r.status_code == 201, r.text
        bodies[purpose] = r.json()
    assert "following up" in bodies["follow_up"]["body"].lower()
    assert "thank you" in bodies["thank_you"]["body"].lower()
    assert "confirming my availability" in bodies["interview_confirmation"]["body"].lower()
    assert "offering me" in bodies["negotiation"]["body"].lower()
    assert len({d["subject"] for d in bodies.values()}) == 4
    assert (await client.post(f"{API}/jobs/{jid}/drafts/generate", json={"purpose": "spam"})).status_code == 400

    company_drafts = (await client.get(f"{API}/jobs/{jid}/drafts")).json()
    assert len(company_drafts) == 5
    assert company_drafts[0]["created_at"] >= company_drafts[-1]["created_at"]

    # Edit the draft before sending.
    edited = await client.patch(
        f"{API}/emails/{draft['id']}",
        json={"to_email": "hiring@acmerobotics.example", "subject": "Application: AI Engineer (Jordan)", "body": "Polished body."},
    )
    assert edited.status_code == 200, edited.text
    eb = edited.json()
    assert eb["to_email"] == "hiring@acmerobotics.example"
    assert eb["subject"] == "Application: AI Engineer (Jordan)" and eb["body"] == "Polished body."
    assert (await client.get(f"{API}/emails/{draft['id']}")).json()["subject"] == "Application: AI Engineer (Jordan)"

    # Email listing filters.
    assert len((await client.get(f"{API}/emails", params={"job_id": jid})).json()) == 5
    assert len((await client.get(f"{API}/emails", params={"status": "draft"})).json()) == 5

    # Discarding keeps the row for history but marks it discarded.
    assert (await client.delete(f"{API}/emails/{draft['id']}")).status_code == 204
    discarded = (await client.get(f"{API}/emails/{draft['id']}")).json()
    assert discarded["status"] == "discarded"
    assert "email_discarded" in [e["type"] for e in (await client.get(f"{API}/jobs/{jid}")).json()["events"]]

    # A draft generated for a task is linked to it.
    task = (await client.post(f"{API}/tasks", json={"title": "Follow up with Acme recruiter"})).json()
    tdraft = (
        await client.post(f"{API}/emails/generate", json={"task_id": task["id"], "purpose": "follow_up", "job_application_id": jid})
    ).json()
    assert tdraft["task_id"] == task["id"] and tdraft["job_application_id"] == jid
    assert len((await client.get(f"{API}/emails", params={"task_id": task["id"]})).json()) == 1
    task_after = (await client.get(f"{API}/tasks/{task['id']}")).json()
    assert task_after["status"] == "active"

    # Drafts keep their link while the job is in the trash, and are detached once it is gone for good.
    assert (await client.delete(f"{API}/jobs/{jid}")).status_code == 204
    kept = (await client.get(f"{API}/emails/{tdraft['id']}")).json()
    assert kept["job_application_id"] == jid
    assert (await client.delete(f"{API}/trash")).json() == {"deleted": 1}
    orphan = (await client.get(f"{API}/emails/{tdraft['id']}")).json()
    assert orphan["job_application_id"] is None


async def test_sending_requires_explicit_confirmation_and_gmail(client, user, monkeypatch):
    job = await _job(client, stage="applied")
    draft = (
        await client.post(f"{API}/jobs/{job['id']}/drafts/generate", json={"purpose": "follow_up"})
    ).json()
    did = draft["id"]

    # 1. No confirmation -> rejected, draft untouched.
    no_confirm = await client.post(f"{API}/emails/{did}/send", json={"confirm": False})
    assert no_confirm.status_code == 400
    assert no_confirm.json()["error"]["code"] == "send_confirmation_required"
    assert (await client.get(f"{API}/emails/{did}")).json()["status"] == "draft"

    # 2. Confirmed but Gmail is not configured -> clear error, still a draft.
    not_configured = await client.post(f"{API}/emails/{did}/send", json={"confirm": True})
    assert not_configured.status_code == 400
    assert not_configured.json()["error"]["code"] == "gmail_not_configured"
    assert (await client.get(f"{API}/emails/{did}")).json()["status"] == "draft"

    # Gmail integration status and connect reflect the missing server credentials.
    status = (await client.get(f"{API}/integrations/gmail/status")).json()
    assert status == {"configured": False, "connected": False, "email": None, "can_connect": False}
    connect = await client.get(f"{API}/integrations/gmail/connect")
    assert connect.status_code == 400
    assert connect.json()["error"]["code"] == "gmail_not_configured"
    assert (await client.delete(f"{API}/integrations/gmail")).status_code == 204

    # 3. Gmail configured on the server but account not connected -> gmail_not_connected.
    # Only the configuration check is patched; there are still no real Google credentials.
    from app.integrations import gmail as gmail_module

    monkeypatch.setattr(gmail_module, "is_configured", lambda: True)
    not_connected = await client.post(f"{API}/emails/{did}/send", json={"confirm": True})
    assert not_connected.status_code == 400
    assert not_connected.json()["error"]["code"] == "gmail_not_connected"

    # Store a (fake) credential for this user so the send path can be exercised end-to-end.
    import uuid as _uuid

    from app.core.crypto import encrypt_secret
    from app.core.db import SessionLocal
    from app.models.job import GmailCredential

    async with SessionLocal() as db:
        db.add(
            GmailCredential(
                user_id=_uuid.UUID(user["user"]["id"]),
                email="pilot.sender@gmail.example",
                access_token_encrypted=encrypt_secret("fake-access-token"),
                token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )
        await db.commit()

    status = (await client.get(f"{API}/integrations/gmail/status")).json()
    assert status["configured"] is True and status["connected"] is True
    assert status["email"] == "pilot.sender@gmail.example" and status["can_connect"] is True
    assert (await client.get(f"{API}/emails/gmail/status")).json()["connected"] is True

    # Blank recipient / subject are refused before any network call.
    no_subject = (await client.patch(f"{API}/emails/{did}", json={"subject": " "})).json()
    assert no_subject["subject"] == ""
    blocked = await client.post(f"{API}/emails/{did}/send", json={"confirm": True})
    assert blocked.status_code == 400
    assert blocked.json()["error"]["code"] == "empty_draft"
    await client.patch(f"{API}/emails/{did}", json={"subject": "Following up on the AI Engineer application"})

    # Fake Gmail transport: capture what would be sent and return a message id.
    sent_requests: list[dict] = []

    class _FakeResponse:
        status_code = 200

        @staticmethod
        def json():
            return {"id": "gmail-msg-12345"}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None, headers=None, **kwargs):
            sent_requests.append({"url": url, "json": json, "headers": headers or {}})
            return _FakeResponse()

    monkeypatch.setattr(gmail_module.httpx, "AsyncClient", _FakeAsyncClient)

    # Link a follow-up task to the job's second draft so mark_task_done can be observed.
    task = (
        await client.post(
            f"{API}/tasks", json={"title": "Follow up with Dana at Acme", "job_application_id": job["id"]}
        )
    ).json()
    linked = (await client.post(f"{API}/emails/generate", json={"task_id": task["id"], "job_application_id": job["id"], "purpose": "follow_up"})).json()
    assert (await client.get(f"{API}/jobs/{job['id']}")).json()["linked_tasks_count"] == 1

    # Save an edited cover letter as a new PDF. The text is long enough for several pages and has a "&",
    # which must be escaped when the PDF is written.
    letter = await client.post(f"{API}/jobs/{job['id']}/attachments?kind=cover_letter",
                               files={"file": ("letter.txt", b"Dear recruiter", "text/plain")})
    original_id = letter.json()["id"]
    edited = "Dear hiring team,\n\n" + "Experience with Python & SQL.\n" * 80 + "Best regards, Alex"
    result = await client.post(f"{API}/jobs/documents/{original_id}/versions", json={
        "name": "Tailored letter", "text": edited, "format": "pdf",
    })
    assert result.status_code == 201, result.text
    letter_id = result.json()["id"]
    assert (await client.get(f"{API}/jobs/documents/{letter_id}/text")).json()["text"] == edited
    # Editing creates a new file; the uploaded one stays as it was.
    assert (await client.get(f"{API}/tasks/attachments/{original_id}/download")).content == b"Dear recruiter"
    pdf_bytes = (await client.get(f"{API}/tasks/attachments/{letter_id}/download")).content
    from io import BytesIO
    from pypdf import PdfReader
    pages = PdfReader(BytesIO(pdf_bytes)).pages
    assert len(pages) > 1
    assert "Best regards, Alex" in pages[-1].extract_text()
    sent = await client.post(f"{API}/emails/{linked['id']}/send", json={
        "confirm": True, "mark_task_done": False, "attachment_ids": [letter_id],
    })
    assert sent.status_code == 200, sent.text
    sb = sent.json()
    assert sb["status"] == "sent" and sb["sent_at"] is not None
    assert sb["message_id"] == "gmail-msg-12345" and sb["error"] is None
    assert len(sent_requests) == 1
    req = sent_requests[0]
    assert req["url"].endswith("/gmail/v1/users/me/messages/send")
    assert req["headers"]["Authorization"] == "Bearer fake-access-token"
    # Decode the message handed to Gmail and check the attached file byte for byte.
    import base64
    from email import policy
    from email.parser import BytesParser

    mime = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(req["json"]["raw"]))
    attachment, = mime.iter_attachments()
    assert attachment.get_filename() == "Tailored letter.pdf"
    assert attachment.get_content_type() == "application/pdf"
    assert attachment.get_payload(decode=True) == pdf_bytes
    # Task was NOT completed because mark_task_done=False, but the task link survived.
    assert (await client.get(f"{API}/tasks/{task['id']}")).json()["status"] == "active"
    assert (await client.get(f"{API}/emails/{linked['id']}")).json()["task_id"] == task["id"]

    # Sent drafts can no longer be edited, resent or discarded.
    again = await client.post(f"{API}/emails/{linked['id']}/send", json={"confirm": True})
    assert again.status_code == 400 and again.json()["error"]["code"] == "draft_already_sent"
    edit_sent = await client.patch(f"{API}/emails/{linked['id']}", json={"subject": "Changed"})
    assert edit_sent.status_code == 400 and edit_sent.json()["error"]["code"] == "draft_already_sent"
    discard_sent = await client.delete(f"{API}/emails/{linked['id']}")
    assert discard_sent.status_code == 400

    # Sending a follow-up email moves an "applied" job to "follow_up_required".
    job_after = (await client.get(f"{API}/jobs/{job['id']}")).json()
    assert job_after["stage"] == "follow_up_required", "a sent follow-up should move an applied job forward"
    event_types = [e["type"] for e in job_after["events"]]
    assert "email_sent" in event_types and "email_drafted" in event_types

    # A second, older draft can still be sent explicitly (mark_task_done=True with no task attached).
    sent2 = await client.post(f"{API}/emails/{did}/send", json={"confirm": True, "mark_task_done": True})
    assert sent2.status_code == 200, sent2.text
    assert sent2.json()["status"] == "sent" and sent2.json()["message_id"] == "gmail-msg-12345"
    assert len(sent_requests) == 2

    # Disconnect removes the credential.
    assert (await client.delete(f"{API}/integrations/gmail")).status_code == 204
    status = (await client.get(f"{API}/integrations/gmail/status")).json()
    assert status["connected"] is False and status["email"] is None


async def test_follow_up_and_interview_reminders_are_created_and_delivered(client, user):
    now = datetime.now(timezone.utc)
    soon = await _job(
        client,
        company="Reminder Co",
        role="ML Engineer",
        stage="interview_scheduled",
        follow_up_at=(now + timedelta(minutes=30)).isoformat(),
        interview_at=(now + timedelta(minutes=45)).isoformat(),
    )
    # A rejected job produces no reminders.
    await _job(client, company="Closed Co", role="Dev", stage="rejected", follow_up_at=(now + timedelta(minutes=30)).isoformat())

    # Reminders exist as pending rows; ticking the scheduler after they come due delivers once.
    from app.core.db import SessionLocal
    from app.services.reminders import run_scheduler_tick

    later = now + timedelta(hours=2)
    async with SessionLocal() as db:
        first = await run_scheduler_tick(db, now=later)
        assert first["errors"] == 0
        second = await run_scheduler_tick(db, now=later)
        assert second["delivered"] == 0, "reminders must be idempotent across ticks"

    # "At least" because the same tick may also create daily or weekly summaries.
    notes = (await client.get(f"{API}/notifications")).json()
    assert notes["unread_count"] >= 2
    kinds = {n["kind"] for n in notes["items"]}
    assert "followup" in kinds and "interview" in kinds
    # Rejected applications never remind.
    assert not any("Closed Co" in (n["title"] + n["body"]) for n in notes["items"])
    follow_note = next(n for n in notes["items"] if n["kind"] == "followup")
    assert "Reminder Co" in (follow_note["title"] + follow_note["body"])

    # Mark one read then all read.
    assert (await client.post(f"{API}/notifications/{follow_note['id']}/read")).status_code == 200
    after_one = (await client.get(f"{API}/notifications")).json()
    assert after_one["unread_count"] == notes["unread_count"] - 1
    marked = await client.post(f"{API}/notifications/read-all")
    assert marked.status_code == 200 and marked.json()["updated"] == after_one["unread_count"]
    assert (await client.get(f"{API}/notifications", params={"unread_only": True})).json()["items"] == []

    # Unknown notification id is rejected cleanly.
    assert (await client.post(f"{API}/notifications/00000000-0000-0000-0000-000000000000/read")).status_code == 400
    _ = soon


# Two uploads with the same file name are both kept, and only on their own application.
async def test_application_documents_keep_versions_and_belong_to_one_job(client, user):
    original = "  Engineer role\n\n    Apply by Friday.  "
    job = await _job(client, job_description=original)
    updated = await client.patch(f"{API}/jobs/{job['id']}", json={"job_description": "Updated role"})
    assert updated.json()["original_text"] == original
    other = await _job(client, company="Another company")
    path = f"{API}/jobs/{job['id']}/attachments"
    ids = []
    for content in [b"First letter", b"Revised letter"]:
        saved = await client.post(path, params={"kind": "cover_letter"}, files={"file": ("letter.txt", content, "text/plain")})
        assert saved.status_code == 201, saved.text
        assert saved.json()["kind"] == "cover_letter"
        ids.append(saved.json()["id"])
    assert {item["id"] for item in (await client.get(path)).json()} == set(ids)
    assert (await client.get(f"{API}/jobs/{other['id']}/attachments")).json() == []
    attachment = f"{API}/tasks/attachments/{ids[0]}"
    assert (await client.get(f"{attachment}/download")).content == b"First letter"
    assert (await client.delete(attachment)).status_code == 204
    assert [item["id"] for item in (await client.get(path)).json()] == ids[1:]


async def test_library_defaults_edits_and_application_copies(client, user):
    library = f"{API}/jobs/documents"
    async def upload(kind, filename):
        res = await client.post(library, params={"kind": kind}, files={"file": (filename, b"Original text", "text/plain")})
        assert res.status_code == 201, res.text
        return res.json()["id"]

    first = await upload("resume", "general.txt")
    second = await upload("resume", "technical.txt")
    letter = await upload("cover_letter", "intro.txt")
    # The first upload of each kind is the default until the user chooses another.
    assert (await client.get(library)).json()["defaults"] == {"resume": first, "cover_letter": letter}
    assert (await client.put(f"{library}/{second}/default")).status_code == 204
    version = (await client.post(f"{library}/{letter}/versions", json={"name": "Tailored letter", "text": "Dear team,\nMy new letter."})).json()
    assert version["filename"] == "Tailored letter.docx"
    assert (await client.get(f"{library}/{version['id']}/text")).json()["text"] == "Dear team,\nMy new letter."
    await client.put(f"{library}/{version['id']}/default")
    # A new application gets its own copies of the defaults.
    job = await _job(client)
    files = (await client.get(f"{API}/jobs/{job['id']}/attachments")).json()
    assert {f["filename"] for f in files} == {"technical.txt", "Tailored letter.docx"}
    assert job["resume"]["id"] != second
    # So deleting the library file does not break the application.
    await client.delete(f"{API}/tasks/attachments/{second}")
    assert (await client.get(f"{API}/tasks/attachments/{job['resume']['id']}/download")).content == b"Original text"
    # An explicit choice wins over the defaults; None means no resume.
    another = await _job(client, document_selection={"resume": None, "cover_letter": letter})
    files = (await client.get(f"{API}/jobs/{another['id']}/attachments")).json()
    assert [f["filename"] for f in files] == ["intro.txt"]
    # Another user can neither read the document nor attach it to an application.
    async with _make_client() as foreign:
        await signup(foreign, email="document-owner@example.com")
        assert (await foreign.get(f"{library}/{letter}/text")).status_code == 404
        assert (await foreign.get(library)).json()["items"] == []
        refused = await foreign.post(f"{API}/jobs", json={"company": "Other", "role": "Engineer",
                                     "document_selection": {"cover_letter": letter}})
        assert refused.status_code == 400
        assert (await foreign.get(f"{API}/jobs")).json()["total"] == 0


# Checks the rule-made application email: the most relevant measured result comes first, numbers that are
# not in the resume are refused, and **bold** becomes HTML with user text escaped.
def test_application_metrics_and_gmail_formatting():
    import base64
    from email import policy
    from email.parser import BytesParser
    from app.agents.application_email import application_body, evidence, supported
    from app.integrations.gmail import _encode_message

    resume = "Built a retrieval pipeline for 300+ doctors.\nReduced forecasting error by 23%."
    facts = {"role": "Forecasting analyst", "resume_excerpt": resume,
             "resume_highlights": evidence(resume, "Forecasting analyst")}
    body = application_body(facts)
    assert body.index("23%") < body.index("300+")
    assert supported(body, facts)
    assert not supported(body.replace("23%", "99%"), facts)
    raw = _encode_message("a@example.com", "b@example.com", "Application", body + "\n<x>")
    msg = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
    assert "**" not in msg.get_body(("plain",)).get_content()
    rich = msg.get_body(("html",)).get_content()
    assert "<strong>23%</strong>" in rich and "&lt;x&gt;" in rich
