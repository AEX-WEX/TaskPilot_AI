from __future__ import annotations

import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import BadRequestError
from app.integrations import gmail as gmail_service
from app.models.job import EmailDraft
from app.models.task import Attachment
from app.models.user import User
from app.schemas.job import (
    AttachmentRef,
    DocumentLibraryOut,
    DocumentVersionIn,
    EmailDraftOut,
    EmailDraftUpdate,
    EmailGenerateIn,
    EmailSendIn,
    GmailStatusOut,
    JDExtractIn,
    JDExtractOut,
    JobApplicationCreate,
    JobApplicationOut,
    JobApplicationUpdate,
    JobListOut,
    JobStageUpdate,
)
from app.services import job_documents
from app.services import attachments as attachment_service
from app.services import email as email_service
from app.services import jobs as job_service

router = APIRouter(prefix="/jobs", tags=["jobs"])
emails_router = APIRouter(prefix="/emails", tags=["emails"])
gmail_router = APIRouter(prefix="/integrations/gmail", tags=["integrations"])


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

@router.get("", response_model=JobListOut)
async def list_jobs(
    stage: str | None = None, active_only: bool = False, search: str | None = None, limit: int = Query(200, ge=1, le=500),
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return await job_service.list_jobs(db, user, stage=stage, active_only=active_only, search=search, limit=limit)


@router.get("/documents", response_model=DocumentLibraryOut)
async def document_library(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    items, defaults = await job_documents.library(db, user)
    return {"items": items, "defaults": defaults}


@router.post("/documents", response_model=AttachmentRef, status_code=201)
async def upload_library_document(kind: Literal["resume", "cover_letter"], file: UploadFile = File(...),
                                  user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await attachment_service.save_upload(db, user, file, kind="library_" + kind, extract_text=True)


@router.put("/documents/{file_id}/default", status_code=204)
async def default_document(file_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await job_documents.set_default(db, user, file_id)


@router.get("/documents/{file_id}/text")
async def document_text(file_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    file = await job_documents.editable(db, user, file_id)
    text = file.extracted_text or attachment_service._extract_text(
        attachment_service.resolve_file(file).read_bytes(), Path(file.filename).suffix.lower())
    return {"text": text or ""}


@router.post("/documents/{file_id}/versions", response_model=AttachmentRef, status_code=201)
async def edit_document(file_id: uuid.UUID, data: DocumentVersionIn, user: User = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    file = await job_documents.editable(db, user, file_id)
    return await job_documents.save_version(db, user, file, data.name, data.text, data.format)


@router.post("/parse-jd", response_model=JDExtractOut)
async def parse_jd(data: JDExtractIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await job_service.extract_job_description(db, user, data.text)


class JobBulkIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["delete", "stage"]
    stage: str | None = None


@router.post("/bulk")
async def bulk_jobs(data: JobBulkIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"affected": await job_service.bulk_action(db, user, data.ids, data.action, data.stage)}


@router.post("/reorder")
async def reorder_jobs(body: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    ids = []
    for raw in body.get("ids") or []:
        try:
            ids.append(uuid.UUID(str(raw)))
        except Exception:  # noqa: BLE001
            continue
    return {"updated": await job_service.reorder_jobs(db, user, ids)}


@router.post("", response_model=JobApplicationOut, status_code=201)
async def create_job(data: JobApplicationCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.create_job(db, user, data)
    return await job_service.serialize_job(db, user, job)


@router.get("/{job_id}", response_model=JobApplicationOut)
async def get_job(job_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    return await job_service.serialize_job(db, user, job)


@router.patch("/{job_id}", response_model=JobApplicationOut)
async def update_job(job_id: uuid.UUID, data: JobApplicationUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    job = await job_service.update_job(db, user, job, data)
    return await job_service.serialize_job(db, user, job)


@router.delete("/{job_id}", status_code=204)
async def delete_job(job_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    await job_service.delete_job(db, user, job)


@router.post("/{job_id}/stage", response_model=JobApplicationOut)
async def change_stage(job_id: uuid.UUID, data: JobStageUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    job = await job_service.change_stage(db, user, job, data.stage, data.note)
    return await job_service.serialize_job(db, user, job)


@router.post("/{job_id}/notes")
async def add_note(job_id: uuid.UUID, body: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    note = str(body.get("note") or "").strip()
    if not note:
        raise BadRequestError("Note cannot be empty.")
    await job_service.add_note_event(db, user, job, note)
    return {"ok": True}


@router.post("/{job_id}/resume", response_model=AttachmentRef, status_code=201)
async def upload_resume(job_id: uuid.UUID, file: UploadFile = File(...), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    return await job_service.attach_resume(db, user, job, file)


@router.post("/{job_id}/attachments", response_model=AttachmentRef, status_code=201)
async def upload_job_document(
    job_id: uuid.UUID, kind: Literal["cover_letter", "portfolio", "other"],
    file: UploadFile = File(...), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    job = await job_service.get_job_or_404(db, user, job_id)
    return await attachment_service.save_upload(db, user, file, kind=kind, job_application_id=job.id)


@router.get("/{job_id}/attachments", response_model=list[AttachmentRef])
async def job_attachments(job_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    return await attachment_service.list_for_job(db, user, job.id)


@router.post("/{job_id}/drafts/generate", response_model=EmailDraftOut, status_code=201)
async def generate_job_draft(job_id: uuid.UUID, data: EmailGenerateIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    task = None
    if data.task_id:
        from app.services import tasks as task_service

        task = await task_service.get_task_or_404(db, user, data.task_id)
    draft, _meta = await email_service.generate_email_draft(
        db, user, job=job, task=task, purpose=data.purpose, tone=data.tone, instructions=data.instructions,
    )
    return draft


@router.get("/{job_id}/drafts", response_model=list[EmailDraftOut])
async def job_drafts(job_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, job_id)
    return await job_service.list_email_drafts(db, user, job_id=job.id)


# ---------------------------------------------------------------------------
# Email drafts
# ---------------------------------------------------------------------------

class GenerateDraftIn(EmailGenerateIn):
    job_application_id: uuid.UUID | None = None


@emails_router.get("", response_model=list[EmailDraftOut])
async def list_drafts(
    job_id: uuid.UUID | None = None, task_id: uuid.UUID | None = None, status: str | None = None,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    rows = await job_service.list_email_drafts(db, user, job_id=job_id)
    if task_id is not None:
        rows = [d for d in rows if d.task_id == task_id]
    if status:
        rows = [d for d in rows if d.status == status]
    return rows


@emails_router.post("/generate", response_model=EmailDraftOut, status_code=201)
async def generate_draft(data: GenerateDraftIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await job_service.get_job_or_404(db, user, data.job_application_id) if data.job_application_id else None
    task = None
    if data.task_id:
        from app.services import tasks as task_service

        task = await task_service.get_task_or_404(db, user, data.task_id)
    draft, _meta = await email_service.generate_email_draft(
        db, user, job=job, task=task, purpose=data.purpose, tone=data.tone, instructions=data.instructions,
    )
    return draft


@emails_router.get("/{draft_id}", response_model=EmailDraftOut)
async def get_draft(draft_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await job_service.get_email_draft_or_404(db, user, draft_id)


@emails_router.patch("/{draft_id}", response_model=EmailDraftOut)
async def update_draft(draft_id: uuid.UUID, data: EmailDraftUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    draft = await job_service.get_email_draft_or_404(db, user, draft_id)
    return await email_service.update_email_draft(db, user, draft, data)


@emails_router.delete("/{draft_id}", status_code=204)
async def discard_draft(draft_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    draft = await job_service.get_email_draft_or_404(db, user, draft_id)
    await job_service.discard_email_draft(db, user, draft)


@emails_router.post("/{draft_id}/send", response_model=EmailDraftOut)
async def send_draft(draft_id: uuid.UUID, data: EmailSendIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Send a draft. Requires explicit confirm=true — nothing is ever sent implicitly."""
    if not data.confirm:
        raise BadRequestError(
            "Sending needs explicit confirmation. Review the recipient, subject and body, then confirm.",
            code="send_confirmation_required",
        )
    draft = await job_service.get_email_draft_or_404(db, user, draft_id)
    return await gmail_service.send_draft_via_gmail(
        db, user, draft, mark_task_done=data.mark_task_done, attachment_ids=data.attachment_ids,
    )



@emails_router.get("/gmail/status", response_model=GmailStatusOut)
async def gmail_status_shortcut(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await gmail_service.gmail_status(db, user)


# ---------------------------------------------------------------------------
# Gmail integration
# ---------------------------------------------------------------------------

@gmail_router.get("/status", response_model=GmailStatusOut)
async def gmail_status(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await gmail_service.gmail_status(db, user)


@gmail_router.get("/connect")
async def gmail_connect(user: User = Depends(get_current_user)):
    return {"auth_url": gmail_service.build_auth_url(user), "configured": gmail_service.is_configured()}


@gmail_router.get("/callback")
async def gmail_callback(code: str | None = None, state: str | None = None, error: str | None = None, db: AsyncSession = Depends(get_db)):
    base = settings.frontend_url.rstrip("/")
    if error or not code or not state:
        q = urlencode({"gmail": "error", "reason": error or "missing_code"})
        return RedirectResponse(url=f"{base}/settings?{q}")
    try:
        await gmail_service.handle_oauth_callback(db, code, state)
        return RedirectResponse(url=f"{base}/settings?{urlencode({'gmail': 'connected'})}")
    except Exception as exc:  # noqa: BLE001
        q = urlencode({"gmail": "error", "reason": str(exc)[:160]})
        return RedirectResponse(url=f"{base}/settings?{q}")


@gmail_router.delete("", status_code=204)
async def gmail_disconnect(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await gmail_service.disconnect_gmail(db, user)
