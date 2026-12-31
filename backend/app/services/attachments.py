"""Attachment storage: local filesystem (free), validated size/type, text extraction for resumes.

Files are saved as <upload_dir>/<user id>/<random name>, and an Attachment row keeps the original name.
Used for task files, job application files and the document library. The extracted text of a resume is
later used to write application emails.
"""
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
# Limit for the text read out of one file.
MAX_EXTRACT_CHARS = 60_000


def _safe_name(name: str) -> str:
    """Clean the client's file name: drop any folder part and unusual characters."""
    base = Path(name or "file").name
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip() or "file"
    return base[:180]


def _extract_text(raw: bytes, ext: str) -> str | None:
    """Text of a PDF, Word (.docx) or plain text file.

    Returns None for other types, including old .doc, and for files that cannot be read, so a bad file never
    blocks the upload.
    """
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            parts: list[str] = []
            total = 0
            # 40 pages is far more than a resume, and it limits the work on a huge PDF.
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
    """Check and store one uploaded file, then create its Attachment row.

    Commits. The caller must check that the task or job belongs to the user. `source_text` is used when the text
    is already known, so it is not read back from the file. Raises 400 for a wrong type, an empty file or a file
    over the size limit.
    """
    filename = _safe_name(file.filename or "file")
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise BadRequestError(f"File type '{ext or 'unknown'}' is not allowed.", code="unsupported_file_type")
    if kind in {"resume", "library_resume", "library_cover_letter"} and ext not in RESUME_EXTENSIONS:
        raise BadRequestError("Documents must be PDF, TXT, MD, DOC or DOCX files.", code="unsupported_resume_type")
    limit = int(settings.max_upload_mb) * 1024 * 1024
    # Read in 1 MB pieces, so a file that is too big is refused without loading all of it.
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
    # A random name on disk avoids clashes and keeps the client's name out of the path.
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
        # Relative to the upload folder, so the folder can be moved.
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
    """Load an attachment only if it belongs to the user."""
    att = (
        await db.execute(select(Attachment).where(Attachment.id == attachment_id, Attachment.user_id == user.id))
    ).scalar_one_or_none()
    if att is None:
        raise NotFoundError("Attachment not found.")
    return att


def resolve_file(att: Attachment) -> Path:
    """Full path of the stored file. Raises 404 if the file is missing or the path leaves the upload folder."""
    root = settings.upload_path
    path = (root / att.stored_path).resolve()
    if not str(path).startswith(str(root)) or not path.is_file():
        raise NotFoundError("Attachment file is missing from storage.")
    return path


async def delete_attachment(db: AsyncSession, user: User, att: Attachment) -> None:
    """Delete the row, commit, then delete the file.

    In this order a failed commit never leaves a row without its file. A file that cannot be deleted is ignored.
    """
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
