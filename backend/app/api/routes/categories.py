"""Categories (/categories) and tags (/tags).

Every user starts with a set of default categories and always keeps at least one. The keywords and
weight of a category are used by the rule engine that sorts and prioritises tasks.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.db import INCLUDE_TRASHED, get_db
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.timeutil import ensure_utc, utcnow
from app.models.task import Category, Tag, Task, task_tags
from app.models.user import User
from app.schemas.task import CategoryCreate, CategoryOut, CategoryUpdate, CategoryWithStatsOut
from app.services import tasks as task_service
from app.services.taxonomy import slugify

router = APIRouter(prefix="/categories", tags=["categories"])


# Lists categories with task counts for the categories page.
@router.get("", response_model=list[CategoryWithStatsOut])
async def list_categories(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    cats = list((await db.execute(select(Category).where(Category.user_id == user.id).order_by(Category.sort_order.asc(), Category.created_at.asc()))).scalars().all())
    # One query for all tasks, counted in Python below. Subtasks are left out, as in the task lists.
    rows = list(
        (
            await db.execute(
                select(Task.category_id, Task.status, Task.due_at).where(Task.user_id == user.id, Task.parent_id.is_(None))
            )
        ).all()
    )
    now = utcnow()
    active: dict = {}
    completed: dict = {}
    overdue: dict = {}
    for cid, status, due in rows:
        if status == "active":
            active[cid] = active.get(cid, 0) + 1
            if due is not None and ensure_utc(due) < now:
                overdue[cid] = overdue.get(cid, 0) + 1
        # Archived tasks are not counted at all.
        elif status == "completed":
            completed[cid] = completed.get(cid, 0) + 1
    out = []
    for c in cats:
        a, done, od = active.get(c.id, 0), completed.get(c.id, 0), overdue.get(c.id, 0)
        total = a + done
        out.append(
            CategoryWithStatsOut(
                **CategoryOut.model_validate(c).model_dump(),
                active_count=a, completed_count=done, overdue_count=od, total_count=total,
                completion_rate=round(done / total, 3) if total else 0.0,
            )
        )
    return out


# Adds a category at the end of the list. Returns 409 when the name gives a slug that already exists.
@router.post("", response_model=CategoryOut, status_code=201)
async def create_category(data: CategoryCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    base = slugify(data.name)
    if not base:
        raise BadRequestError("Category name must include letters or numbers.")
    slug = base
    existing = set((await db.execute(select(Category.slug).where(Category.user_id == user.id))).scalars().all())
    if slug in existing:
        raise ConflictError("A category with that name already exists.")
    max_order = (await db.execute(select(func.max(Category.sort_order)).where(Category.user_id == user.id))).scalar_one_or_none()
    cat = Category(
        user_id=user.id, name=" ".join(data.name.split())[:80], slug=slug, description=data.description or "",
        color=data.color, keywords=list(data.keywords or []), is_system=False, base_weight=data.base_weight,
        sort_order=int(max_order or 0) + 1,
    )
    db.add(cat)
    await db.commit()
    await db.refresh(cat)
    return cat


# Changes only the fields that were sent. The slug stays the same after a rename, because it is used in page
# links and filters.
@router.patch("/{category_id}", response_model=CategoryOut)
async def update_category(category_id: uuid.UUID, data: CategoryUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    cat = await task_service.get_category_or_404(db, user.id, category_id)
    fields = data.model_fields_set
    if "name" in fields and data.name:
        cat.name = " ".join(data.name.split())[:80]
    if "description" in fields and data.description is not None:
        cat.description = data.description
    if "color" in fields and data.color:
        cat.color = data.color
    if "keywords" in fields and data.keywords is not None:
        cat.keywords = list(data.keywords)
    if "base_weight" in fields and data.base_weight is not None:
        cat.base_weight = int(data.base_weight)
    await db.commit()
    await db.refresh(cat)
    return cat


# Deletes a category and moves its tasks to "other", or to the first one left when there is no "other".
@router.delete("/{category_id}", status_code=204)
async def delete_category(category_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    cat = await task_service.get_category_or_404(db, user.id, category_id)
    others = list((await db.execute(select(Category).where(Category.user_id == user.id, Category.id != cat.id))).scalars().all())
    if not others:
        raise BadRequestError("You need at least one category.")
    fallback = next((c for c in others if c.slug == "other"), others[0])
    # Include tasks in the trash, so they still have a category if they are restored.
    tasks = list((await db.execute(select(Task).where(Task.user_id == user.id, Task.category_id == cat.id).execution_options(**INCLUDE_TRASHED))).unique().scalars().all())
    for t in tasks:
        t.category_id = fallback.id
        t.category = fallback
        # The user did not choose this category, so the rules may classify the task again later.
        t.category_source = "rule"
        t.category_override = False
    # Save the moved tasks first: deleting a category empties it on tasks that still point to it.
    await db.flush()
    await db.delete(cat)
    await db.commit()


# Saves the order from the "ids" list. Invalid ids and other users' ids are ignored.
@router.post("/reorder")
async def reorder_categories(body: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    ids = []
    for raw in body.get("ids") or []:
        try:
            ids.append(uuid.UUID(str(raw)))
        except Exception:  # noqa: BLE001
            continue
    cats = {c.id: c for c in (await db.execute(select(Category).where(Category.user_id == user.id))).scalars().all()}
    for idx, cid in enumerate(ids):
        if cid in cats:
            cats[cid].sort_order = idx
    await db.commit()
    return {"updated": len(ids)}


tags_router = APIRouter(prefix="/tags", tags=["tags"])


# Lists tags by name, each with the number of tasks that use it.
@tags_router.get("")
async def list_tags(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    tags = list((await db.execute(select(Tag).where(Tag.user_id == user.id).order_by(Tag.name.asc()))).scalars().all())
    counts = dict(
        (
            await db.execute(
                select(task_tags.c.tag_id, func.count())
                .select_from(task_tags)
                .join(Tag, Tag.id == task_tags.c.tag_id)
                .where(Tag.user_id == user.id)
                .group_by(task_tags.c.tag_id)
            )
        ).all()
    )
    return {"items": [{"id": str(t.id), "name": t.name, "count": int(counts.get(t.id, 0))} for t in tags]}


# Removes the tag from every task and then deletes it. The tasks stay.
@tags_router.delete("/{tag_id}", status_code=204)
async def delete_tag(tag_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    tag = (await db.execute(select(Tag).where(Tag.id == tag_id, Tag.user_id == user.id))).scalar_one_or_none()
    if tag is None:
        raise NotFoundError("Tag not found.")
    await db.execute(delete(task_tags).where(task_tags.c.tag_id == tag.id))
    await db.delete(tag)
    await db.commit()
