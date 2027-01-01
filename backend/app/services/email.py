"""Email drafting service (draft only — sending lives behind an explicit approval endpoint).

Used by the /jobs and /emails routes and by the assistant graph. It collects facts about the application,
lets app/agents/pipeline.py write the text (AI or rules), and saves an EmailDraft. Sending is done in
app/integrations/gmail.py.
"""
from __future__ import annotations

from app.core.tracing import traced

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.application_email import evidence
from app.agents.pipeline import (
    PAYLOAD_PURPOSES,
    _detect_email_purpose,
    deterministic_email,
    draft_email_content,
)
from app.core.errors import BadRequestError, NotFoundError
from app.core.timeutil import ensure_utc, iso, utcnow
from app.models.job import EmailDraft, JobApplication, JobApplicationEvent
from app.models.task import Attachment, Task
from app.models.user import User
from app.schemas.job import EmailDraftUpdate

# Characters of resume text put in the prompt.
RESUME_TEXT_LIMIT = 12000


async def latest_resume(db: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID | None) -> Attachment | None:
    """The newest resume attached to this application, or None."""
    if job_id is None:
        return None
    return (
        await db.execute(
            select(Attachment)
            .where(
                Attachment.user_id == user_id,
                Attachment.job_application_id == job_id,
                Attachment.kind == "resume",
            )
            .order_by(Attachment.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def build_email_facts(
    db: AsyncSession,
    user: User,
    *,
    job: JobApplication | None,
    task: Task | None = None,
) -> dict:
    """Everything the email writer may use.

    The model gets only this data, so long texts are cut to keep the prompt a reasonable size.
    """
    resume = await latest_resume(db, user.id, job.id) if job is not None else None
    facts: dict = {
        "sender_name": user.name,
        "sender_email": user.email,
        "company": job.company if job else None,
        "role": job.role if job else None,
        "recruiter_name": job.recruiter_name if job else None,
        "recruiter_email": job.recruiter_email if job else None,
        "location": job.location if job else None,
        "stage": job.stage if job else None,
        "application_link": job.application_link if job else None,
        "job_description_excerpt": ((job.job_description or "")[:6000] or None) if job else None,
        "applied_at": iso(job.applied_at) if job else None,
        "follow_up_at": iso(job.follow_up_at) if job else None,
        "interview_at": iso(job.interview_at) if job else None,
        "application_notes": (job.notes or "")[:800] if job else None,
        "resume_filename": resume.filename if resume else None,
        "resume_excerpt": ((resume.extracted_text or "")[:RESUME_TEXT_LIMIT] or None) if resume else None,
        "task_title": task.title if task else None,
        "task_notes": ((task.notes or task.description or "")[:800] or None) if task else None,
    }
    if resume and resume.extracted_text and job:
        # The 8 resume lines that fit this job best. Lines with measured results rank higher.
        highlights = evidence(resume.extracted_text, job.role + " " + (job.job_description or ""))[:8]
        facts["resume_highlights"] = highlights
    return facts


@traced("generate_email_draft")
async def generate_email_draft(
    db: AsyncSession,
    user: User,
    *,
    job: JobApplication | None,
    task: Task | None = None,
    purpose: str = "follow_up",
    tone: str = "professional",
    instructions: str | None = None,
    now: datetime | None = None,
    use_ai: bool = True,
) -> tuple[EmailDraft, dict]:
    """Write an email and save it as a draft.

    Nothing is sent. Commits, and adds an entry to the application's history. The caller must check that `job`
    belongs to the user. Returns the draft and details about how it was written.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    if purpose not in PAYLOAD_PURPOSES:
        raise BadRequestError(f"Unknown email purpose '{purpose}'.")
    if task is not None and task.user_id != user.id:
        raise NotFoundError("Task not found.")
    facts = await build_email_facts(db, user, job=job, task=task)
    content, meta = await draft_email_content(
        db, user, facts,
        purpose=purpose, tone=tone, instructions=instructions,
        now=now, tz_name=user.timezone or "UTC", use_ai=use_ai,
    )
    # Use the address from the generated content, else the recruiter's saved address. It may stay empty.
    to_email = (str(content.to_email).strip() if content.to_email else None) or (job.recruiter_email if job else None)
    draft = EmailDraft(
        user_id=user.id,
        job_application_id=job.id if job else None,
        task_id=task.id if task else None,
        to_email=to_email,
        subject=content.subject.strip()[:400],
        body=content.body.strip(),
        purpose=purpose,
        status="draft",
        provider="gmail",
        generated_by=f"{meta.get('provider', 'rules')}:{meta.get('model') or 'rules'}"[:80],
    )
    db.add(draft)
    if job is not None:
        db.add(
            JobApplicationEvent(
                application_id=job.id, user_id=user.id, type="email_drafted",
                note=f"{PAYLOAD_PURPOSES.get(purpose, purpose)} email drafted" + (f" ({meta.get('provider')})" if meta.get("used_ai") else ""),
            )
        )
    await db.commit()
    await db.refresh(draft)
    meta["to_email"] = to_email
    meta["needs_recipient"] = not bool(to_email)
    return draft, meta


async def find_job_for_message(db: AsyncSession, user_id: uuid.UUID, message: str) -> JobApplication | None:
    """Guess which application a chat message is about, by looking for its names in the text."""
    apps = list(
        (await db.execute(select(JobApplication).where(JobApplication.user_id == user_id).order_by(JobApplication.updated_at.desc()))).scalars().all()
    )
    if not apps:
        return None
    low = (message or "").lower()

    # Full names count most. Single words need 4 or more letters, so short common words do not match.
    def score(app: JobApplication) -> int:
        s = 0
        if app.company and app.company.lower() in low:
            s += 3
        if app.role and app.role.lower() in low:
            s += 3
        for word in (app.company or "").lower().split():
            if len(word) >= 4 and word in low:
                s += 2
        for word in (app.role or "").lower().split():
            if len(word) >= 4 and word not in {"with", "from", "that", "this"} and word in low:
                s += 1
        if app.recruiter_name and app.recruiter_name.lower() in low:
            s += 2
        if app.recruiter_email and app.recruiter_email.lower() in low:
            s += 2
        return s

    ranked = sorted(apps, key=lambda a: (score(a), a.updated_at), reverse=True)
    if score(ranked[0]) > 0:
        return ranked[0]
    # No explicit match: use the most recently active application (still grounded in the user's data).
    return apps[0]


async def draft_for_message(
    db: AsyncSession, user: User, message: str, *, now: datetime | None = None, use_ai: bool = True
) -> tuple[EmailDraft, dict]:
    """Draft an email from a free chat message: guess the purpose and the application, then generate."""
    purpose = _detect_email_purpose(message)
    job = await find_job_for_message(db, user.id, message)
    instructions = message.strip()[:2000]
    return await generate_email_draft(
        db, user, job=job, purpose=purpose, tone="professional", instructions=instructions, now=now, use_ai=use_ai,
    )


async def update_email_draft(db: AsyncSession, user: User, draft: EmailDraft, data: EmailDraftUpdate) -> EmailDraft:
    """Save the user's edits to a draft. Commits. A sent email is a record, so it cannot be changed."""
    if draft.status == "sent":
        raise BadRequestError("Sent emails cannot be edited.", code="draft_already_sent")
    fields = data.model_fields_set
    if "to_email" in fields:
        draft.to_email = str(data.to_email) if data.to_email else None
    if "subject" in fields and data.subject is not None:
        draft.subject = data.subject.strip()[:400]
    if "body" in fields and data.body is not None:
        draft.body = data.body[:40000]
    await db.commit()
    await db.refresh(draft)
    return draft
