"""JSON export / import for user data (portable backup, merge or replace).

Used by the /settings/export and /settings/import routes in app/api/routes/settings.py. "merge" adds the file's content next
to the existing data; importing the same file twice makes copies. "replace" deletes the user's data first.
Uploaded files, chats, secrets and trashed items are not part of an export. The import file is untrusted:
values are cleaned and cut, and ids are never reused, only mapped to new rows of this user.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError
from app.core.timeutil import ensure_utc, iso, parse_dt, utcnow
from app.models.ai import AssistantConversation, AssistantMessage
from app.models.job import EmailDraft, GmailCredential, JobApplication, JobApplicationEvent
from app.models.productivity import Notification, Reminder
from app.models.task import Attachment, Category, Tag, Task, TaskActivity, TaskDependency, TaskEmbedding, task_tags
from app.models.user import User, UserPreference
from app.schemas.settings import PreferencesOut
from app.services import tasks as task_service
from app.services.auth import get_preferences
from app.services.links import normalize_link
from app.services.recurrence import clean_streak_state
from app.services.taxonomy import seed_categories, slugify

EXPORT_VERSION = 1


def _dt(value: Any) -> datetime | None:
    """Read a date from the file. A broken date becomes None instead of stopping the import."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return ensure_utc(value)
    try:
        return parse_dt(str(value))
    except Exception:  # noqa: BLE001
        return None


async def export_user_data(db: AsyncSession, user: User) -> dict:
    """Build the whole export as one JSON-safe dict. Items in the trash are left out by the session filter."""
    cats = list((await db.execute(select(Category).where(Category.user_id == user.id).order_by(Category.sort_order.asc()))).scalars().all())
    cat_by_id = {c.id: c for c in cats}
    tasks = list((await db.execute(select(Task).where(Task.user_id == user.id))).unique().scalars().all())
    deps = list((await db.execute(select(TaskDependency).where(TaskDependency.task_id.in_([t.id for t in tasks])))).scalars().all()) if tasks else []
    task_ids = {t.id for t in tasks}

    # Subtasks are nested under their parent (one level), so only top-level tasks get the extra lists.
    def dump_task(t: Task, *, top: bool = True) -> dict:
        cat = cat_by_id.get(t.category_id)
        out = {
            "id": str(t.id),
            "title": t.title,
            "description": t.description,
            "original_text": (t.ai_meta or {}).get("original_text"),
            "notes": t.notes,
            "status": t.status,
            "category_slug": cat.slug if cat else None,
            "category_source": t.category_source,
            "category_override": bool(t.category_override),
            "priority": int(t.priority),
            "priority_source": t.priority_source,
            "priority_override": bool(t.priority_override),
            "priority_score": t.priority_score,
            "priority_explanation": t.priority_explanation,
            "ai_suggested_priority": t.ai_suggested_priority,
            "ai_priority_reason": t.ai_priority_reason,
            "due_at": iso(t.due_at),
            "suggested_due_at": iso(t.suggested_due_at),
            "suggested_due_reason": t.suggested_due_reason,
            "estimate_minutes": t.estimate_minutes,
            "link": t.link,
            "recurrence": t.recurrence,
            "streak_state": t.streak_state,
            "tags": [tg.name for tg in (t.tags or [])],
            "position": t.position,
            "source": t.source,
            "completed_at": iso(t.completed_at),
            "archived_at": iso(t.archived_at),
            "created_at": iso(t.created_at),
        }
        if top:
            # Skip links to tasks that are not in this export.
            out["depends_on"] = [str(d.depends_on_task_id) for d in deps if d.task_id == t.id and d.depends_on_task_id in task_ids]
            out["subtasks"] = [dump_task(s, top=False) for s in tasks if s.parent_id == t.id]
        return out

    jobs = list((await db.execute(select(JobApplication).where(JobApplication.user_id == user.id))).unique().scalars().all())
    drafts = list((await db.execute(select(EmailDraft).where(EmailDraft.user_id == user.id))).scalars().all())
    pref = await get_preferences(db, user.id)
    prefs_out = PreferencesOut.model_validate(pref).model_dump()
    return {
        "format": "taskpilot-export",
        "version": EXPORT_VERSION,
        "exported_at": iso(utcnow()),
        "user": {"name": user.name, "email": user.email, "timezone": user.timezone},
        "preferences": prefs_out,
        "categories": [
            {
                "slug": c.slug, "name": c.name, "description": c.description, "color": c.color,
                "keywords": list(c.keywords or []), "is_system": bool(c.is_system), "base_weight": c.base_weight,
                "sort_order": c.sort_order,
            }
            for c in cats
        ],
        "tasks": [dump_task(t) for t in tasks if t.parent_id is None],
        "job_applications": [
            {
                "id": str(j.id), "company": j.company, "role": j.role, "stage": j.stage,
                "recruiter_name": j.recruiter_name, "recruiter_email": j.recruiter_email,
                "original_text": (j.ai_meta or {}).get("original_text"),
                "job_description": j.job_description, "application_link": j.application_link,
                "location": j.location, "applied_at": iso(j.applied_at), "follow_up_at": iso(j.follow_up_at),
                "interview_at": iso(j.interview_at), "notes": j.notes, "position": j.position, "source": j.source,
                "created_at": iso(j.created_at),
                "events": [
                    {"type": e.type, "from_stage": e.from_stage, "to_stage": e.to_stage, "note": e.note, "created_at": iso(e.created_at)}
                    for e in (j.events or [])
                ],
            }
            for j in jobs
        ],
        "email_drafts": [
            {
                "job_application_id": str(d.job_application_id) if d.job_application_id else None,
                "to_email": d.to_email, "subject": d.subject, "body": d.body, "purpose": d.purpose, "status": d.status,
                "sent_at": iso(d.sent_at), "generated_by": d.generated_by, "created_at": iso(d.created_at),
            }
            for d in drafts
        ],
    }


async def _wipe_user_data(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Delete the user's data for a "replace" import.

    The account, preferences and AI settings stay. Trashed items are deleted too. Does not commit. Stored files
    stay on disk.
    """
    task_ids = select(Task.id).where(Task.user_id == user_id)
    await db.execute(delete(TaskDependency).where((TaskDependency.task_id.in_(task_ids)) | (TaskDependency.depends_on_task_id.in_(task_ids))))
    await db.execute(delete(task_tags).where(task_tags.c.task_id.in_(task_ids)))
    # Mostly children before parents. Where a parent goes first, the foreign key clears itself or cascades.
    for model in (Reminder, Notification, EmailDraft, JobApplicationEvent, JobApplication, Attachment, TaskActivity, TaskEmbedding, Task, Tag, AssistantMessage, AssistantConversation, GmailCredential, Category):
        await db.execute(delete(model).where(model.user_id == user_id))
    await db.flush()


async def import_user_data(db: AsyncSession, user: User, data: dict, *, mode: str = "merge") -> dict:
    """Load an export into the user's account.

    Commits. Bad entries are skipped or fixed, and some give a warning, so one bad item does not usually stop
    the import. Order matters: categories and jobs come before tasks, and dependencies come last. Returns counts
    and warnings, or raises 400 if the file is not an export.
    """
    if not isinstance(data, dict):
        raise BadRequestError("Import payload must be a JSON object.")
    if mode not in {"merge", "replace"}:
        raise BadRequestError("Import mode must be 'merge' or 'replace'.")
    fmt = data.get("format")
    if fmt and fmt != "taskpilot-export":
        raise BadRequestError("This file is not a TaskPilot export.")
    if not isinstance(data.get("tasks", []), list) or not isinstance(data.get("categories", []), list):
        raise BadRequestError("Import file is missing valid 'tasks' or 'categories' lists.")
    warnings: list[str] = []
    imported = {"categories": 0, "tasks": 0, "subtasks": 0, "job_applications": 0, "email_drafts": 0}
    now = utcnow()

    if mode == "replace":
        # The delete is committed here, before the import starts, so a later error
        # does not bring the old data back.
        await _wipe_user_data(db, user.id)
        await db.commit()

    # ---- Categories ----------------------------------------------------------
    existing_cats = list((await db.execute(select(Category).where(Category.user_id == user.id))).scalars().all())
    by_slug: dict[str, Category] = {c.slug: c for c in existing_cats}
    max_order = max([c.sort_order for c in existing_cats], default=0)
    for raw in data.get("categories", []) or []:
        if not isinstance(raw, dict):
            continue
        name = " ".join(str(raw.get("name") or "").split())[:80]
        if not name:
            continue
        slug = slugify(str(raw.get("slug") or name))
        if not slug:
            continue
        color = str(raw.get("color") or "#7A756B")
        if not (len(color) == 7 and color.startswith("#")):
            color = "#7A756B"
        kw = [str(k).strip().lower()[:60] for k in (raw.get("keywords") or []) if str(k).strip()][:40]
        existing = by_slug.get(slug)
        # In merge mode the user's own version of a category wins.
        if existing is not None:
            if mode == "replace":
                existing.name = name
                existing.description = str(raw.get("description") or "")[:2000]
                existing.color = color
                existing.keywords = kw
            continue
        max_order += 1
        cat = Category(
            user_id=user.id, name=name, slug=slug, description=str(raw.get("description") or "")[:2000],
            color=color, keywords=kw, is_system=bool(raw.get("is_system")), base_weight=max(1, min(12, int(raw.get("base_weight") or 5))),
            sort_order=int(raw.get("sort_order") or max_order),
        )
        db.add(cat)
        await db.flush()
        by_slug[slug] = cat
        imported["categories"] += 1
    if mode == "replace":
        # This adds the default categories only when the user has none.
        await seed_categories(db, user.id)
        existing_cats = list((await db.execute(select(Category).where(Category.user_id == user.id))).scalars().all())
        by_slug = {c.slug: c for c in existing_cats}
    elif not existing_cats:
        await seed_categories(db, user.id)
        existing_cats = list((await db.execute(select(Category).where(Category.user_id == user.id))).scalars().all())
        by_slug = {c.slug: c for c in existing_cats}
    # Used for tasks whose category is not known.
    fallback = by_slug.get("other") or next(iter(by_slug.values()), None)

    # A merge keeps the user's current preferences.
    if data.get("preferences") and mode == "replace":
        pref = await get_preferences(db, user.id)
        pd = data["preferences"]
        if isinstance(pd, dict):
            for field in ("reminder_lead_minutes", "daily_summary_enabled", "daily_summary_time", "weekly_summary_enabled",
                          "weekly_summary_day", "weekly_summary_time", "browser_notifications", "work_start", "work_end"):
                if field in pd and pd[field] is not None:
                    try:
                        setattr(pref, field, pd[field])
                    except Exception:  # noqa: BLE001
                        pass
            try:
                # Then set all fields again from the validated copy, which also covers
                # the ones not listed above.
                validated = PreferencesOut.model_validate(pd)
                for field in validated.model_fields_set:
                    setattr(pref, field, getattr(validated, field))
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Preferences were partially imported ({str(exc)[:80]}).")
        await db.flush()

    # ---- Jobs ------------------------------------------------------------------
    # Old id from the file -> new row. Tasks and email drafts use it to find their job.
    job_map: dict[str, JobApplication] = {}
    for raw in data.get("job_applications", []) or []:
        if not isinstance(raw, dict):
            continue
        company = " ".join(str(raw.get("company") or "").split())[:200]
        role = " ".join(str(raw.get("role") or "").split())[:200]
        if not company or not role:
            warnings.append("Skipped a job application without company or role.")
            continue
        from app.models.enums import JOB_STAGES

        stage = str(raw.get("stage") or "to_apply")
        if stage not in JOB_STAGES:
            stage = "to_apply"
        job = JobApplication(
            user_id=user.id, company=company, role=role, stage=stage,
            recruiter_name=(str(raw["recruiter_name"])[:160] if raw.get("recruiter_name") else None),
            recruiter_email=(str(raw["recruiter_email"])[:320] if raw.get("recruiter_email") else None),
            ai_meta={"original_text": raw["original_text"][:40000]} if isinstance(raw.get("original_text"), str) else None,
            job_description=raw.get("job_description"), application_link=raw.get("application_link"),
            location=(str(raw["location"])[:160] if raw.get("location") else None),
            applied_at=_dt(raw.get("applied_at")), follow_up_at=_dt(raw.get("follow_up_at")),
            interview_at=_dt(raw.get("interview_at")), notes=raw.get("notes"),
            position=int(raw.get("position") or 0), source=str(raw.get("source") or "manual")[:16],
        )
        db.add(job)
        await db.flush()
        for ev in raw.get("events") or []:
            if not isinstance(ev, dict) or not ev.get("type"):
                continue
            db.add(
                JobApplicationEvent(
                    application_id=job.id, user_id=user.id, type=str(ev["type"])[:32],
                    from_stage=ev.get("from_stage"), to_stage=ev.get("to_stage"), note=ev.get("note"),
                    created_at=_dt(ev.get("created_at")) or now,
                )
            )
        if raw.get("id"):
            job_map[str(raw["id"])] = job
        imported["job_applications"] += 1

    # ---- Tasks -----------------------------------------------------------------
    existing_ids = set((await db.execute(select(Task.id).where(Task.user_id == user.id))).scalars().all())
    id_map: dict[str, Task] = {}
    pending: list[tuple[dict, Task]] = []

    def task_fields(raw: dict) -> dict:
        """Clean one raw task: limit lengths and use defaults for unknown values."""
        tag_names = [str(x).strip() for x in (raw.get("tags") or []) if str(x).strip()][:20]
        cat = by_slug.get(str(raw.get("category_slug") or "").strip().lower()) or fallback
        p = raw.get("priority")
        try:
            p = max(0, min(3, int(p))) if p is not None else 2
        except Exception:  # noqa: BLE001
            p = 2
        status = raw.get("status") if raw.get("status") in {"active", "completed", "archived"} else "active"
        rec = raw.get("recurrence") if isinstance(raw.get("recurrence"), dict) else None
        return {
            "title": " ".join(str(raw.get("title") or "").split())[:300],
            "description": (str(raw["description"])[:6000] if raw.get("description") else None),
            "notes": (str(raw["notes"])[:50000] if raw.get("notes") else None),
            "status": status,
            "category": cat,
            "category_source": str(raw.get("category_source") or "rule")[:16],
            "category_override": bool(raw.get("category_override")),
            "priority": p,
            "priority_source": str(raw.get("priority_source") or "rule")[:16],
            "priority_override": bool(raw.get("priority_override")),
            "priority_score": raw.get("priority_score"),
            "priority_explanation": raw.get("priority_explanation"),
            "ai_suggested_priority": raw.get("ai_suggested_priority"),
            "ai_priority_reason": raw.get("ai_priority_reason"),
            "due_at": _dt(raw.get("due_at")),
            "suggested_due_at": _dt(raw.get("suggested_due_at")),
            "suggested_due_reason": raw.get("suggested_due_reason"),
            "estimate_minutes": (int(raw["estimate_minutes"]) if raw.get("estimate_minutes") else None),
            "recurrence": rec,
            "tags": tag_names,
            "position": int(raw.get("position") or 0),
            "source": str(raw.get("source") or "manual")[:16],
            "completed_at": _dt(raw.get("completed_at")),
            "archived_at": _dt(raw.get("archived_at")),
            "created_at": _dt(raw.get("created_at")) or now,
        }

    all_raw_top: list[dict] = [t for t in (data.get("tasks") or []) if isinstance(t, dict)]

    async def create_from(raw: dict, *, parent: Task | None = None) -> Task | None:
        """Create one task, or a subtask when `parent` is given.

        Subtasks take category and priority from the parent, not from the file.
        """
        f = task_fields(raw)
        if not f["title"]:
            warnings.append("Skipped a task without a title.")
            return None
        rec = task_service.normalize_recurrence(f["recurrence"]) if f["recurrence"] else None
        created = Task(
            user_id=user.id,
            title=f["title"],
            description=f["description"] if parent is None else (f["description"] or None),
            notes=f["notes"],
            link=normalize_link(raw["link"]) if isinstance(raw.get("link"), str) else None,
            ai_meta={"original_text": raw["original_text"][:6000]} if isinstance(raw.get("original_text"), str) else None,
            status=f["status"],
            category_id=(parent.category_id if parent is not None else (f["category"].id if f["category"] else None)),
            category_source=parent.category_source if parent is not None else f["category_source"],
            category_override=bool(parent.category_override) if parent is not None else f["category_override"],
            priority=parent.priority if parent is not None else f["priority"],
            priority_source=parent.priority_source if parent is not None else f["priority_source"],
            priority_override=bool(parent.priority_override) if parent is not None else f["priority_override"],
            priority_score=None if parent is not None else f["priority_score"],
            priority_explanation=None if parent is not None else f["priority_explanation"],
            ai_suggested_priority=None if parent is not None else f["ai_suggested_priority"],
            ai_priority_reason=None if parent is not None else f["ai_priority_reason"],
            due_at=f["due_at"],
            suggested_due_at=None if parent is not None else f["suggested_due_at"],
            suggested_due_reason=None if parent is not None else f["suggested_due_reason"],
            estimate_minutes=f["estimate_minutes"],
            recurrence=rec,
            streak_state=clean_streak_state(raw.get("streak_state")) if rec else None,
            parent_id=parent.id if parent is not None else None,
            position=f["position"],
            source=f["source"],
            completed_at=f["completed_at"],
            archived_at=f["archived_at"],
            created_at=f["created_at"],
        )
        db.add(created)
        await db.flush()
        if f["tags"]:
            tag_objs = await task_service.get_or_create_tags(db, user.id, f["tags"])
            # Load the empty tag list first. Setting it on a new row would otherwise need a lazy load, which
            # async sessions do not allow.
            await db.refresh(created, attribute_names=["tags"])
            created.tags = tag_objs
        return created

    def remap_job(raw: dict) -> uuid.UUID | None:
        """New id of the job this task belonged to, if the file names one and that job was imported.

        export_user_data does not write `job_application_id` on tasks, so for its files this returns None.
        """
        jid = raw.get("job_application_id")
        if jid and str(jid) in job_map:
            return job_map[str(jid)].id
        return None

    for raw in all_raw_top:
        created = await create_from(raw)
        if created is None:
            continue
        created.job_application_id = remap_job(raw)
        imported["tasks"] += 1
        if raw.get("id"):
            old_id = str(raw["id"])
            id_map[old_id] = created
        else:
            old_id = None
        pending.append((raw, created))
        for sub_raw in raw.get("subtasks") or []:
            if not isinstance(sub_raw, dict):
                continue
            sub = await create_from(sub_raw, parent=created)
            if sub is not None:
                imported["subtasks"] += 1
                if sub_raw.get("id"):
                    id_map[str(sub_raw["id"])] = sub

    # Dependencies after everything exists; ignore any that would reference unknown/cross-user ids.
    touched_targets: set[uuid.UUID] = set()
    for raw, task in pending:
        for dep_old in raw.get("depends_on") or []:
            dep = id_map.get(str(dep_old))
            if dep is None or dep.id == task.id:
                continue
            if task.parent_id is not None:
                continue
            exists = (
                await db.execute(
                    select(TaskDependency).where(TaskDependency.task_id == task.id, TaskDependency.depends_on_task_id == dep.id)
                )
            ).scalar_one_or_none()
            if exists is None:
                db.add(TaskDependency(task_id=task.id, depends_on_task_id=dep.id))
                touched_targets.add(dep.id)

    # ---- Email drafts ------------------------------------------------------------
    for raw in data.get("email_drafts", []) or []:
        if not isinstance(raw, dict):
            continue
        if not (raw.get("subject") or raw.get("body")):
            continue
        status = raw.get("status") if raw.get("status") in {"draft", "sent", "discarded"} else "draft"
        # The status is only a label here: importing never sends anything. Unknown values become "draft".
        draft = EmailDraft(
            user_id=user.id,
            job_application_id=(job_map.get(str(raw.get("job_application_id")), {}).id if job_map.get(str(raw.get("job_application_id"))) else None),
            to_email=raw.get("to_email"), subject=str(raw.get("subject") or "")[:400], body=str(raw.get("body") or ""),
            purpose=raw.get("purpose"), status=status, sent_at=_dt(raw.get("sent_at")) if status == "sent" else None,
            generated_by=str(raw.get("generated_by") or "import")[:80],
        )
        db.add(draft)
        imported["email_drafts"] += 1

    await db.commit()
    _ = existing_ids, touched_targets
    return {"imported": imported, "mode": mode, "warnings": warnings[:25]}
