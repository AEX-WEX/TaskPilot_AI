"""Attachment storage: local filesystem (free), validated size/type, text extraction for resumes."""
from __future__ import annotations

import io
import re
import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import BadRequestError, NotFoundError
from app.models.task import Attachment
from app.models.user import User

ALLOWED_EXTENSIONS = {
    ".pdf", ".txt", ".md", ".markdown", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".csv", ".json", ".doc", ".docx",
}
RESUME_EXTENSIONS = {".pdf", ".txt", ".md", ".doc", ".docx"}
MAX_EXTRACT_CHARS = 60_000


def _safe_name(name: str) -> str:
    base = Path(name or "file").name
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip() or "file"
    return base[:180]


def _extract_text(raw: bytes, ext: str) -> str | None:
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            parts: list[str] = []
            total = 0
            for page in reader.pages[:40]:
                text = (page.extract_text() or "").strip()
                if text:
                    parts.append(text)
                    total += len(text)
                if total >= MAX_EXTRACT_CHARS:
                    break
            out = "\n\n".join(parts).strip()
            return out[:MAX_EXTRACT_CHARS] or None
        if ext == ".docx":
            from docx import Document
            doc = Document(io.BytesIO(raw))
            lines = [p.text for p in doc.paragraphs]
            lines.extend("  ".join(cell.text for cell in row.cells) for table in doc.tables for row in table.rows)
            return "\n".join(lines)[:MAX_EXTRACT_CHARS] or None
        if ext in {".txt", ".md", ".markdown", ".csv", ".json"}:
            text = raw.decode("utf-8", errors="replace").strip()
            return text[:MAX_EXTRACT_CHARS] or None
    except Exception:  # noqa: BLE001
        return None
    return None


async def save_upload(
    db: AsyncSession,
    user: User,
    file: UploadFile,
    *,
    kind: str = "other",
    task_id: uuid.UUID | None = None,
    job_application_id: uuid.UUID | None = None,
    extract_text: bool = False,
    source_text: str | None = None,
) -> Attachment:
    filename = _safe_name(file.filename or "file")
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise BadRequestError(f"File type '{ext or 'unknown'}' is not allowed.", code="unsupported_file_type")
    if kind in {"resume", "library_resume", "library_cover_letter"} and ext not in RESUME_EXTENSIONS:
        raise BadRequestError("Documents must be PDF, TXT, MD, DOC or DOCX files.", code="unsupported_resume_type")
    limit = int(settings.max_upload_mb) * 1024 * 1024
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise BadRequestError(f"File is larger than the {settings.max_upload_mb} MB limit.", code="file_too_large")
        chunks.append(chunk)
    if size == 0:
        raise BadRequestError("The uploaded file is empty.", code="empty_file")
    raw = b"".join(chunks)

    root = settings.upload_path
    subdir = root / str(user.id)
    subdir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    target = subdir / stored_name
    target.write_bytes(raw)

    extracted = source_text
    if extracted is None and (extract_text or ext in {".pdf", ".txt", ".md"}):
        extracted = _extract_text(raw, ext)
    att = Attachment(
        user_id=user.id,
        task_id=task_id,
        job_application_id=job_application_id,
        filename=filename,
        stored_path=f"{user.id}/{stored_name}",
        content_type=file.content_type or "application/octet-stream",
        size_bytes=size,
        kind=kind if kind in {"resume", "task", "jd", "cover_letter", "portfolio", "other", "library_resume", "library_cover_letter"} else "other",
        extracted_text=extracted,
    )
    db.add(att)
    await db.commit()
    await db.refresh(att)
    return att


async def get_attachment_or_404(db: AsyncSession, user: User, attachment_id: uuid.UUID) -> Attachment:
    att = (
        await db.execute(select(Attachment).where(Attachment.id == attachment_id, Attachment.user_id == user.id))
    ).scalar_one_or_none()
    if att is None:
        raise NotFoundError("Attachment not found.")
    return att


def resolve_file(att: Attachment) -> Path:
    root = settings.upload_path
    path = (root / att.stored_path).resolve()
    if not str(path).startswith(str(root)) or not path.is_file():
        raise NotFoundError("Attachment file is missing from storage.")
    return path


async def delete_attachment(db: AsyncSession, user: User, att: Attachment) -> None:
    rel = att.stored_path
    await db.delete(att)
    await db.commit()
    try:
        p = (settings.upload_path / rel).resolve()
        if str(p).startswith(str(settings.upload_path)) and p.is_file():
            p.unlink()
    except Exception:  # noqa: BLE001
        pass


async def list_for_job(db: AsyncSession, user: User, job_id: uuid.UUID) -> list[Attachment]:
    return list(
        (
            await db.execute(
                select(Attachment)
                .where(Attachment.user_id == user.id, Attachment.job_application_id == job_id)
                .order_by(Attachment.created_at.desc())
            )
        ).scalars().all()
    )


async def list_for_task(db: AsyncSession, user: User, task_id: uuid.UUID) -> list[Attachment]:
    return list(
        (
            await db.execute(
                select(Attachment)
                .where(Attachment.user_id == user.id, Attachment.task_id == task_id)
                .order_by(Attachment.created_at.desc())
            )
        ).scalars().all()
    )
