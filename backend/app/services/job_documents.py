"""Reusable application documents and per-application copies.

The user keeps resumes and cover letters in a library (attachment kinds "library_resume" and
"library_cover_letter"). A new job application gets its own copy, so editing or deleting a library file
later does not change what was used for that application. Used by the /jobs/documents routes and
services/jobs.py.
"""
from __future__ import annotations

import io
import shutil
import uuid
from contextlib import ExitStack
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from fastapi import UploadFile
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from app.core.errors import BadRequestError, NotFoundError
from app.models.job import DocumentDefault
from app.models.task import Attachment
from app.models.user import User
from app.services import attachments

KINDS = ("resume", "cover_letter")
LIBRARY_KINDS = tuple("library_" + kind for kind in KINDS)
WORD_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def library(db: AsyncSession, user: User):
    """The user's library files, newest first, and the default file id per kind.

    Kinds in the defaults have no "library_" prefix.
    """
    items = list((await db.scalars(select(Attachment).where(
        Attachment.user_id == user.id, Attachment.kind.in_(LIBRARY_KINDS),
    ).order_by(Attachment.created_at.desc(), Attachment.id))).all())
    defaults = {}
    # Without a saved choice, the oldest file of each kind is the default. Saved choices replace it below.
    for item in reversed(items):
        defaults.setdefault(item.kind.removeprefix("library_"), item.id)
    for row in (await db.scalars(select(DocumentDefault).where(DocumentDefault.user_id == user.id))).all():
        defaults[row.kind] = row.attachment_id
    return items, defaults


async def set_default(db: AsyncSession, user: User, file_id: uuid.UUID):
    """Make a library file the default for its kind. Commits. Raises 404 if it is not in the user's library."""
    # Lock the user row, so two requests at once cannot both try to insert the same default row.
    await db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    file = await attachments.get_attachment_or_404(db, user, file_id)
    if file.kind not in LIBRARY_KINDS:
        raise NotFoundError("Library document not found.")
    kind = file.kind.removeprefix("library_")
    row = await db.get(DocumentDefault, (user.id, kind))
    if row is None:
        db.add(DocumentDefault(user_id=user.id, kind=kind, attachment_id=file.id))
    else:
        row.attachment_id = file.id
    await db.commit()


async def copy_selection(db, user, job, selected, cleanup: ExitStack):
    """Copy library files into a new application.

    `selected` maps kind to file id. None means "use the defaults", and a None file id means "no file of this
    kind". Does not commit: the caller runs `cleanup` to delete the copied files if saving fails.
    """
    items, defaults = await library(db, user)
    by_id = {item.id: item for item in items}
    for kind, file_id in (defaults if selected is None else selected).items():
        if file_id is None:
            continue
        source = by_id.get(file_id)
        # `by_id` holds only this user's files, so this check also blocks other users' ids.
        if source is None or source.kind != "library_" + kind:
            raise BadRequestError("A selected document is unavailable. Choose another version.")
        path = attachments.resolve_file(source)
        target = path.with_name(uuid.uuid4().hex + path.suffix)
        # Register before copying, so a half-written file is removed too.
        cleanup.callback(target.unlink, missing_ok=True)
        shutil.copyfile(path, target)
        db.add(Attachment(user_id=user.id, job_application_id=job.id, kind=kind,
                          filename=source.filename, content_type=source.content_type, size_bytes=source.size_bytes,
                          extracted_text=source.extracted_text, stored_path=f"{user.id}/{target.name}"))


async def editable(db, user, file_id):
    """Load the user's file if it is a resume or cover letter. Other kinds cannot be edited as text."""
    file = await attachments.get_attachment_or_404(db, user, file_id)
    if file.kind not in (*KINDS, *LIBRARY_KINDS):
        raise BadRequestError("Choose a resume or cover letter.")
    return file


def _write_pdf(stream: io.BytesIO, name: str, text: str) -> None:
    """Write plain text as a simple A4 PDF. Empty lines become space."""
    # Vera ships with ReportLab on both Windows and Linux.
    if "DocumentVera" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("DocumentVera", "Vera.ttf"))
    style = ParagraphStyle("Document body", fontName="DocumentVera", fontSize=11, leading=16)
    story = []
    for line in text.splitlines():
        if line.strip():
            # Paragraph reads its text as markup, so <, > and & must be escaped.
            story.append(Paragraph(escape(line), style))
        else:
            story.append(Spacer(1, style.leading))
    document = SimpleDocTemplate(stream, pagesize=A4, title=name, leftMargin=54, rightMargin=54,
                                 topMargin=54, bottomMargin=54)
    document.build(story)


async def save_version(db, user, file, name, text, output_format="docx"):
    """Save edited text as a new file (.docx or .pdf).

    The old file is kept. The original layout is lost because only text is written. Commits through save_upload.
    """
    if not text.strip():
        raise BadRequestError("Enter some document text before saving.")
    stream = io.BytesIO()
    if output_format == "pdf":
        _write_pdf(stream, name, text)
        content_type = "application/pdf"
    else:
        doc = Document()
        for line in text.splitlines():
            doc.add_paragraph(line)
        doc.save(stream)
        content_type = WORD_TYPE
    stream.seek(0)
    filename = (Path(name).stem.strip()[:150] or "Edited document") + "." + output_format
    # Go through save_upload like a normal upload, so the same checks and storage rules apply.
    upload = UploadFile(stream, filename=filename, headers=Headers({"content-type": content_type}))
    return await attachments.save_upload(db, user, upload, kind=file.kind,
                                         job_application_id=file.job_application_id, source_text=text)
