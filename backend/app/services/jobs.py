"""Job application tracker service: CRUD, stages, JD parsing, resume, follow-ups.

Used by the /jobs and /emails routes. Changes are written to the application's event history, and the
interview and follow-up reminders are updated to match. "JD" means job description. Email drafts are written
in services/email.py; here they are only listed, loaded and discarded.
"""
from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import prompts
from app.agents.pipeline import extract_jd_deterministic
from app.agents.schemas import JDExtraction
from app.core.errors import BadRequestError, NotFoundError
from app.core.logging import get_logger
from app.core.timeutil import ensure_utc, utcnow
from app.llm_providers.base import ProviderChainError
from app.llm_providers.router import router
from app.models.enums import JOB_ACTIVE_STAGES, JOB_STAGE_LABELS, JOB_STAGES
from app.models.job import EmailDraft, JobApplication, JobApplicationEvent
from app.models.task import Attachment, Task
from app.models.user import User
from app.schemas.job import JobApplicationCreate, JobApplicationUpdate
from app.services import attachments as attachment_service
from app.services import job_documents, reminders, trash

log = get_logger("services.jobs")


def stage_label(stage: str | None) -> str:
    return JOB_STAGE_LABELS.get(stage or "", "Unknown")


async def get_job_or_404(db: AsyncSession, user: User, job_id: uuid.UUID) -> JobApplication:
    """Load an application only if it belongs to the user."""
    job = (
        await db.execute(select(JobApplication).where(JobApplication.id == job_id, JobApplication.user_id == user.id))
    ).unique().scalar_one_or_none()
    if job is None:
        raise NotFoundError("Job application not found.")
    return job


def _add_event(
    db: AsyncSession, job: JobApplication, event_type: str, *,
    note: str | None = None, from_stage: str | None = None, to_stage: str | None = None, meta: dict | None = None,
) -> None:
    """Add a line to the application's history. The caller commits."""
    db.add(
        JobApplicationEvent(
            application_id=job.id, user_id=job.user_id, type=event_type,
            from_stage=from_stage, to_stage=to_stage, note=note, meta=meta,
        )
    )


async def serialize_jobs(db: AsyncSession, user: User, jobs: list[JobApplication], *, now: datetime | None = None) -> list[dict]:
    """Turn applications into API dicts.

    Task counts and resumes are loaded with one query each for the whole list, not one per application.
    """
    now = ensure_utc(now) or utcnow()
    assert now is not None
    if not jobs:
        return []
    ids = [j.id for j in jobs]
    task_counts = dict(
        (
            await db.execute(
                select(Task.job_application_id, func.count()).where(
                    Task.user_id == user.id, Task.parent_id.is_(None), Task.job_application_id.in_(ids)
                ).group_by(Task.job_application_id)
            )
        ).all()
    )
    resumes: dict[uuid.UUID, Attachment] = {}
    for att in (
        await db.execute(
            select(Attachment)
            .where(Attachment.user_id == user.id, Attachment.job_application_id.in_(ids), Attachment.kind == "resume")
            .order_by(Attachment.created_at.desc())
        )
    ).scalars().all():
        # Rows come newest first, so the first one kept is the latest resume.
        resumes.setdefault(att.job_application_id, att)
    out: list[dict] = []
    for j in jobs:
        resume = resumes.get(j.id)
        follow = ensure_utc(j.follow_up_at)
        out.append({
            "id": j.id, "company": j.company, "role": j.role, "stage": j.stage, "stage_label": stage_label(j.stage),
            "recruiter_name": j.recruiter_name, "recruiter_email": j.recruiter_email,
            "job_description": j.job_description, "application_link": j.application_link, "location": j.location,
            "applied_at": ensure_utc(j.applied_at), "follow_up_at": follow, "interview_at": ensure_utc(j.interview_at),
            "notes": j.notes, "position": j.position, "source": j.source,
            "created_at": ensure_utc(j.created_at), "updated_at": ensure_utc(j.updated_at),
            "events": sorted(j.events or [], key=lambda e: (ensure_utc(e.created_at), str(e.id))),
            "resume": resume, "original_text": (j.ai_meta or {}).get("original_text"),
            "linked_tasks_count": int(task_counts.get(j.id, 0)),
            "follow_up_overdue": bool(
                follow is not None and follow < now and j.stage in JOB_ACTIVE_STAGES and j.stage != "offer_received"
            ),
        })
    return out


async def serialize_job(db: AsyncSession, user: User, job: JobApplication) -> dict:
    return (await serialize_jobs(db, user, [job]))[0]


async def list_jobs(
    db: AsyncSession, user: User, *, stage: str | None = None, active_only: bool = False,
    search: str | None = None, limit: int = 200,
) -> dict:
    """Filtered applications for the board.

    `stage_counts` ignores the filters, so column totals stay correct.
    """
    stmt = select(JobApplication).where(JobApplication.user_id == user.id)
    if stage:
        if stage not in JOB_STAGES:
            raise BadRequestError(f"Unknown stage '{stage}'.")
        stmt = stmt.where(JobApplication.stage == stage)
    if active_only:
        stmt = stmt.where(JobApplication.stage.in_(JOB_ACTIVE_STAGES))
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(JobApplication.company.ilike(pattern) | JobApplication.role.ilike(pattern))
    jobs = list((await db.execute(stmt.order_by(JobApplication.position.asc(), JobApplication.updated_at.desc()).limit(limit))).unique().scalars().all())
    all_stages = dict(
        (
            await db.execute(
                select(JobApplication.stage, func.count()).where(JobApplication.user_id == user.id).group_by(JobApplication.stage)
            )
        ).all()
    )
    stage_counts = {s: int(all_stages.get(s, 0)) for s in JOB_STAGES}
    items = await serialize_jobs(db, user, jobs)
    return {"items": items, "total": len(items), "stage_counts": stage_counts}


async def create_job(db: AsyncSession, user: User, data: JobApplicationCreate, *, extract_resume: bool = True) -> JobApplication:
    """Create an application with its history, reminders and document copies, in one commit.

    A stage past "to_apply" means it was already sent, so `applied_at` is filled in.
    """
    now = utcnow()
    job = JobApplication(
        user_id=user.id,
        company=" ".join(data.company.split())[:200],
        role=" ".join(data.role.split())[:200],
        stage=data.stage,
        recruiter_name=(data.recruiter_name or "").strip() or None,
        recruiter_email=str(data.recruiter_email) if data.recruiter_email else None,
        job_description=data.job_description,
        application_link=data.application_link,
        location=(data.location or "").strip() or None,
        applied_at=ensure_utc(data.applied_at),
        follow_up_at=ensure_utc(data.follow_up_at),
        interview_at=ensure_utc(data.interview_at),
        notes=data.notes,
        source=data.source or "manual",
        ai_meta={**(data.ai_meta or {}), "original_text": data.original_text or data.job_description},
        position=await next_position(db, user.id),
    )
    if job.stage != "to_apply" and job.applied_at is None:
        job.applied_at = now
    db.add(job)
    await db.flush()
    _add_event(db, job, "created", to_stage=job.stage, note="Application added" + (f" from {job.source}" if job.source != "manual" else ""))
    if job.applied_at:
        _add_event(db, job, "applied", to_stage=job.stage, note="Application submitted", meta={"applied_at": str(job.applied_at)})
    # Files are not part of the database transaction. If anything fails here, `cleanup` deletes the copied
    # files. After the commit, pop_all() drops those deletes so the files stay.
    with ExitStack() as cleanup:
        await job_documents.copy_selection(db, user, job, data.document_selection, cleanup)
        await reminders.sync_job_reminders(db, job, now=now)
        await db.commit()
        cleanup.pop_all()
    await db.refresh(job)
    return job


async def next_position(db: AsyncSession, user_id: uuid.UUID) -> int:
    """Position after the user's last application."""
    current = (await db.execute(select(func.max(JobApplication.position)).where(JobApplication.user_id == user_id))).scalar_one_or_none()
    return int(current) + 1 if current is not None else 0


async def update_job(db: AsyncSession, user: User, job: JobApplication, data: JobApplicationUpdate) -> JobApplication:
    """Save only the fields the client sent and add history entries. Commits.

    Reminders are rebuilt when the stage changed, or when a follow-up or interview date was sent.
    """
    fields = data.model_fields_set
    now = utcnow()
    stage_changed = False
    for field in ("company", "role", "recruiter_name", "recruiter_email", "job_description", "application_link", "location", "notes"):
        if field in fields:
            value = getattr(data, field)
            if field in ("company", "role") and value is not None:
                value = " ".join(str(value).split())[:200]
            if field == "recruiter_email" and value is not None:
                value = str(value)
            setattr(job, field, value)
    if "stage" in fields and data.stage is not None and data.stage != job.stage:
        old = job.stage
        job.stage = data.stage
        stage_changed = True
        _add_event(db, job, "stage_changed", from_stage=old, to_stage=job.stage, note=f"Stage moved from {stage_label(old)} to {stage_label(job.stage)}")
        if data.stage != "to_apply" and job.applied_at is None:
            job.applied_at = now
    for field in ("applied_at", "follow_up_at", "interview_at"):
        if field in fields:
            setattr(job, field, ensure_utc(getattr(data, field)))
    await db.flush()
    if stage_changed or any(f in fields for f in ("follow_up_at", "interview_at")):
        await reminders.sync_job_reminders(db, job, now=now)
    if any(f in fields for f in ("company", "role", "stage", "follow_up_at", "interview_at", "recruiter_name", "recruiter_email", "applied_at", "location", "notes")):
        _add_event(db, job, "updated", note="Details updated")
    await db.commit()
    await db.refresh(job)
    _ = now
    return job


async def change_stage(db: AsyncSession, user: User, job: JobApplication, stage: str, note: str | None = None) -> JobApplication:
    """Move an application to another stage, add it to the history and refresh reminders.

    Commits. Moving to "applied" also sets a follow-up date 7 days ahead if there is none.
    """
    if stage not in JOB_STAGES:
        raise BadRequestError(f"Unknown stage '{stage}'.")
    now = utcnow()
    old = job.stage
    job.stage = stage
    if stage != "to_apply" and job.applied_at is None:
        job.applied_at = now
    if stage == "applied" and job.follow_up_at is None:
        job.follow_up_at = now + timedelta(days=7)
    if stage == "interview_scheduled" and job.follow_up_at is None:
        job.follow_up_at = None
    await db.flush()
    if old != stage:
        _add_event(
            db, job, "stage_changed", from_stage=old, to_stage=stage,
            note=note or f"Stage moved from {stage_label(old)} to {stage_label(stage)}",
        )
    elif note:
        _add_event(db, job, "note", to_stage=stage, note=note)
    await reminders.sync_job_reminders(db, job, now=now)
    await db.commit()
    await db.refresh(job)
    return job


async def add_note_event(db: AsyncSession, user: User, job: JobApplication, note: str) -> None:
    _add_event(db, job, "note", note=note[:1000])
    await db.commit()


async def delete_job(db: AsyncSession, user: User, job: JobApplication) -> None:
    """Move the application to the trash, where it can be restored. Commits."""
    await trash.trash_jobs(db, [job])


async def bulk_action(db: AsyncSession, user: User, ids: list[uuid.UUID], action: str, stage: str | None = None) -> int:
    """Delete or move many applications.

    Ids of other users are ignored. Stage changes are committed one by one. Returns how many were changed.
    """
    jobs = list(
        (await db.execute(select(JobApplication).where(JobApplication.user_id == user.id, JobApplication.id.in_(ids)))).unique().scalars().all()
    )
    if action == "delete":
        return await trash.trash_jobs(db, jobs)
    if stage not in JOB_STAGES:
        raise BadRequestError("Choose a valid stage.")
    for job in jobs:
        await change_stage(db, user, job, stage)
    return len(jobs)


async def attach_resume(db: AsyncSession, user: User, job: JobApplication, file) -> Attachment:
    """Store an uploaded resume with its text, which is later used for application emails. Commits."""
    att = await attachment_service.save_upload(
        db, user, file, kind="resume", job_application_id=job.id, extract_text=True,
    )
    _add_event(db, job, "resume_uploaded", note=f"Resume uploaded: {att.filename}")
    await db.commit()
    return att


# ---------------------------------------------------------------------------
# JD parsing
# ---------------------------------------------------------------------------

async def extract_job_description(db: AsyncSession, user: User, text: str, *, use_ai: bool = True) -> dict:
    """Read company, role, contact and more from a pasted job description.

    Saves no application; it only fills the form. Uses the AI model first. The rules always run too, and are the
    full result when no model answers.
    """
    provider, used_ai, model = "rules", False, None
    parsed: JDExtraction | None = None
    errors: list = []
    if use_ai:
        try:
            res = await router.complete(
                db, user, messages=prompts.jd_messages(text), schema=JDExtraction, task_type="jd", max_tokens=800,
            )
            parsed = res.parsed if isinstance(res.parsed, JDExtraction) else JDExtraction.model_validate(res.parsed)
            provider, used_ai, model = res.provider, True, res.model
        except ProviderChainError as exc:
            errors = exc.errors[-2:]
        except Exception as exc:  # noqa: BLE001
            log.warning("jd_llm_failed", error=str(exc)[:200])
            errors.append({"provider": "jd", "kind": "error", "message": str(exc)[:200]})
    det = await extract_jd_deterministic(text)
    if parsed is None:
        parsed = det
    else:
        # Fill gaps deterministically so the user never loses grounded facts.
        for field in ("company", "role", "location", "recruiter_email", "application_link", "recruiter_name", "summary", "notes"):
            if not getattr(parsed, field, None) and getattr(det, field, None):
                setattr(parsed, field, getattr(det, field))
        if not parsed.skills:
            parsed.skills = det.skills
        if not parsed.suggested_follow_up_days:
            parsed.suggested_follow_up_days = det.suggested_follow_up_days
    days = parsed.suggested_follow_up_days or 5
    days = max(1, min(int(days), 60))
    out = parsed.model_dump()
    out["skills"] = [str(s)[:60] for s in (parsed.skills or []) if str(s).strip()][:12]
    out["notes"] = parsed.notes or ("Suggested follow-up: " + str(days) + " days after applying.")
    out["provider"] = provider
    out["used_ai"] = used_ai
    out["model"] = model
    out["errors"] = errors
    return out


async def suggest_follow_up_from_jd(text: str, now: datetime | None = None) -> datetime | None:
    now = ensure_utc(now) or utcnow()
    parsed = await extract_jd_deterministic(text)
    if parsed.suggested_follow_up_days:
        return now + timedelta(days=int(parsed.suggested_follow_up_days))
    return None


async def list_email_drafts(db: AsyncSession, user: User, *, job_id: uuid.UUID | None = None, limit: int = 100) -> list[EmailDraft]:
    """The user's email drafts, newest first, including sent and discarded ones."""
    stmt = select(EmailDraft).where(EmailDraft.user_id == user.id)
    if job_id is not None:
        stmt = stmt.where(EmailDraft.job_application_id == job_id)
    return list((await db.execute(stmt.order_by(EmailDraft.created_at.desc()).limit(limit))).scalars().all())


async def get_email_draft_or_404(db: AsyncSession, user: User, draft_id: uuid.UUID) -> EmailDraft:
    draft = (
        await db.execute(select(EmailDraft).where(EmailDraft.id == draft_id, EmailDraft.user_id == user.id))
    ).scalar_one_or_none()
    if draft is None:
        raise NotFoundError("Email draft not found.")
    return draft


async def discard_email_draft(db: AsyncSession, user: User, draft: EmailDraft) -> None:
    """Mark a draft as discarded and keep the row. Commits. A sent email cannot be discarded."""
    if draft.status == "sent":
        raise BadRequestError("Sent emails cannot be discarded.", code="draft_already_sent")
    draft.status = "discarded"
    if draft.job_application_id:
        job = await db.get(JobApplication, draft.job_application_id)
        if job is not None and job.user_id == user.id:
            _add_event(db, job, "email_discarded", note=f"Draft discarded: {draft.subject}"[:500])
    await db.commit()


async def reorder_jobs(db: AsyncSession, user: User, ids: list[uuid.UUID]) -> int:
    """Save a new order for the given applications.

    They swap the positions they already have, so other applications keep their place. Commits.
    """
    jobs = list((await db.execute(select(JobApplication).where(JobApplication.user_id == user.id, JobApplication.id.in_(ids)))).unique().scalars().all())
    by_id = {j.id: j for j in jobs}
    ordered = [by_id[i] for i in ids if i in by_id]
    slots = sorted(j.position for j in ordered)
    for job, slot in zip(ordered, slots):
        job.position = slot
    await db.commit()
    return len(ordered)
